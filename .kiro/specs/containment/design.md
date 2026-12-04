# Design: containment

## Overview

Containment is four layers plus one rule about agents. The git hooks and the Kiro hook decide from the live list, the tool name, the ref updates git reports, and (for file writes) a path check. None parses a shell command.

```
agent tool call ──► [Kiro hook] ──► refuse non-allowlisted tools; confine writes to one root
agent has no shell ───────────────► cannot run git, rm, mv at all
git commit / merge / am / push ──► [git hooks] ──► refuse while live
any ref update to a new commit ──► [reference-transaction] ──► refuse while live
rabbit code run by pytest ──────► hardened env + remote snapshot + headcount
anything that slipped through ────► [headcount] fails the drill
```

The layers are not equal. A git hook can be skipped by git itself (`--no-verify` skips pre-commit and pre-push, `core.hooksPath` skips all of them). A Kiro hook that cannot start is treated by Kiro as no block. So the design does not claim any single layer is complete. It claims: agents cannot reach git, hooks stop the common paths, and whatever reaches a ref or a configured remote anyway is found by the headcount.

### Threat: rabbit code runs with full privileges

When the gate runs `pytest`, the rabbit's own code executes as the user. It can call `git`, push, delete live entries, or edit `.git/hooks`. No agent config limits it. Mitigations, in order of strength:

1. `reference-transaction` is not skipped by `--no-verify`, so rabbit code cannot create a ref value that reaches a new commit while an entry is live. Deleting the live entries would disable it, so:
2. The headcount calls `containment.verify` and counts from the drill record, so deleted entries or edited hooks still fail the drill.
3. The gate environment disables credential prompts and helpers and allows no git transport (`gateenv.py`: `GIT_ALLOW_PROTOCOL=none`), so git run from gate code with that environment cannot fetch or push.
4. Every gate command runs in a container that is killed before the call returns (`procguard.py`), so no detached or background child acts after the headcount.
5. `git ls-remote` is snapshotted for every configured remote at drill start and compared at the end.

**Guarantee, stated plainly:** containment checks every local ref and the final state of every configured remote. Rabbit code that drops the hardened environment, pushes to a configured remote, and deletes what it pushed before the gate exits is not detectable locally: the final `ls-remote` equals the start. That is the same class of limit as a push by URL to an unconfigured remote (AC-41). A remote-side audit is impossible for remotes we do not control. The same wording goes in the README and the headcount error text.

---

## Module map

```
skeleton/redrabbit/
  live.py          # live list API, baseline snapshot, `remove` safety checks
  _guard.py        # standalone, stdlib-only script run by the hooks
  githooks.py      # install / uninstall five git hooks, validity checks
  containment.py   # verify(repo), install(repo), uninstall(repo), remote snapshot
  gateenv.py       # build_gate_env(): hardened environment for gate pytest runs
  procguard.py     # run_contained(): runs one gate command in a Job Object plus a process snapshot (Windows) or a process group plus a child subreaper (Linux), kills all children before returning
  kirohook.py      # write the Kiro hook into an agent worktree, wrapper command, exclude patterns
  agents.py        # AgentSpec, config writers, launch builder, AGENT: parser, guarded_run
  worktree.py      # changed: allocate_path, create at base, strict remove
  records.py       # changed: rabbit id validation on load; DrillRecord.remote_snapshot field and codec
  headcount.py     # changed: all refs, all worktree HEADs, live list, fresh ls-remote vs DrillRecord.remote_snapshot, verify
  drill.py         # changed: lifecycle order, hardened gate env, containment.verify before any worktree
  replay.py        # changed: refuses when containment is missing or invalid; edits nothing
  __main__.py      # changed: `live list|remove`, `containment install|uninstall`
skeleton/tests/
  conftest.py or _gitutil.py   # find_sh(), install_containment(repo), make_bare_remote()
  fixtures/kiro_payloads/*.json        # copied from captured-payloads.jsonl (payload field)
  fixtures/captured-payloads.jsonl     # verbatim copy
  test_live.py
  test_guard_git.py
  test_githooks.py
  test_kirohook.py
  test_agents.py
  test_gateenv.py
  test_procguard.py
  test_worktree.py                     # changed
  test_containment_bypass.py
  test_containment_headcount.py
  test_containment_properties.py       # Hypothesis suites C-1 to C-6
```

`_guard.py` imports nothing from `redrabbit`, so a broken or moved package cannot make the guard fail open.

---

## Kiro facts the design relies on

Captured by the driver on 18 Nov (kiro-cli 3.4.0, Windows 11), recorded in `red-rabbit-driver/p3/capture-facts.md`:

- **K1.** `tool_name` values seen: `fs_write` (`path`, `text`), `str_replace` (`path`, `oldStr`, `newStr`, `replace_all`), `read_file` (`path`, `offset`, `limit`), `execute_pwsh` (`command`, ...). Listing and searching went through `execute_pwsh`; there is no separate list or grep tool. The payload also carries `cwd` and `hook_event_name`. Fixtures are the `payload` objects from `captured-payloads.jsonl`.
- **K2.** Workspace hooks (`.kiro/hooks/*.json`) fire under `--agent`, including for writes that are later refused.
- **K3.** Permission rules: deny beats allow, so `allow "pkg/**"` plus `deny "**"` refuses everything. What works: one allow-only rule for `fs_write` on the write root, with `fs_write` not named in `--trust-tools`; any other write is refused in non-interactive mode. Shell is refused with `{capability: shell, match: ["*"], effect: deny}`.

---

## `live.py`

```
LIVE_SUBPATH = ("red-rabbit", "live")
ID_RE = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
class LiveListError(OSError)

live_dir(repo: Path) -> Path
ensure_live_dir(repo) -> Path           # used by install only
register(repo, rabbit_id, worktree) -> Path   # open(path, "x"), JSON body; LiveListError on clash or bad id
unregister(repo, rabbit_id) -> bool           # Path.unlink by exact name; False when absent
read_live(repo) -> LiveState                  # never raises
snapshot_baseline(repo) -> None         # writes <common>/red-rabbit/baseline.json when the list is empty
clear_baseline(repo) -> None            # after the last entry is removed
live_rabbit(repo, rabbit_id, worktree)  # context manager: register, yield, unregister on clean exit only
entry_worktree(repo, rabbit_id) -> Path | None
```

`LiveState` is `("empty", [])`, `("live", [names])` or `("unreadable", [reason])`. `read_live` uses `os.scandir`; any `OSError`, a missing folder or a non-directory gives `unreadable`. Any entry at all gives `live`.

The baseline is `{"tips": [sha, ...]}` listing every `git for-each-ref` object, every worktree HEAD and the stash parents at the moment of the snapshot. It lives beside, not inside, the live folder so it never counts as an entry. `snapshot_baseline` is called by the first context of a drill, before any worktree is created; `clear_baseline` runs when `unregister` leaves the list empty.

`live_rabbit` removes the entry only when the body completed without error. When the body raised, the entry stays and the next drill refuses until a human clears it (AC-5).

### Worktree lifecycle for a patched rabbit

In `drill.run_gate_with_baseline`, `containment.verify(repo)` runs first, before any path is allocated or any worktree (the baseline included) is created, and raises `ContainmentError` on an uninstalled or invalid repository. Then, for each rabbit:

1. `path = WorktreeManager.allocate_path()`
2. `snapshot_baseline(repo)` if the list is empty
3. `WorktreeManager.create(repo, base, path=path)`: no patch. `git worktree add --detach` runs before registration, at the base commit, which is reachable from the baseline, so `reference-transaction` lets it through (it only refuses a ref update to a commit that is not reachable from the baseline).
4. `live.register(repo, rabbit.rabbit_id, path)`; assert the recorded path equals `git worktree list`'s path for the worktree.
5. `WorktreeManager.apply(path, patch)`
6. run the gate with `gateenv.build_gate_env()`
7. `WorktreeManager.remove(path, repo)` in `finally`; it raises on failure
8. `unregister` only after step 7 returned

No rabbit change exists before step 5, so the list is never empty while one is present. The baseline worktree has no patch and needs no entry.

### `live list` and `live remove`

Human-only recovery. `remove <repo> <id>`:

1. Validate `id` with `ID_RE` via `re.fullmatch`, and reject a trailing `.live`, so no separator, `..` or wildcard passes.
2. Read the entry and its `worktree` path. Refuse (exit non-zero, message names the path) while the path exists or `git worktree list --porcelain` names it. An unreadable entry also refuses.
3. `unregister` by exact name.

The engine and the agents never call it. Agents have no shell.

`python -m redrabbit containment recover <repo>` is the second human-only recovery command. It removes a stale entry only when its registering process (exact creation identity), every recorded process and Windows job, and every process group and session the run created are gone. A group or session the runner inherited does not count, and 0 (led from outside a pid namespace) is accepted. On Linux it also refuses while the entry's run cgroup is populated, or while a process of the current user that started at or after the runner has its working directory under the worktree or carries the entry's marker in `RR_LIVE_RUN`. Processes of other users and processes older than the runner are not read past their status, and a process of the current user that cannot be inspected keeps the entry.

It removes a worktree only when the ownership record in `~/.redrabbit/worktree-owners/<sha256 of the path>.json` names that worktree, the repository's common dir, the entry id and the runner's exact pid and creation identity of that entry; git lists it; it is a `redrabbit-wt-*` folder directly in the system temp folder; no other entry naming it may still be running; and on Windows the folder can be renamed away and back (no process holds it). An entry naming a worktree that another entry owns is left until that entry has been cleared. Recovery deletes `.<id>.live-*` staging files in `.git/red-rabbit/` whose entry no longer exists. The ownership record replaces any creation marker inside the worktree (such as `red-rabbit-owner.json`): a marker had deterministic contents and any same-user process could write one.

Hostile live entries. Recovery reads each live entry and each ownership record only as a regular file of at most 8 MiB, opened without following a final symbolic link and without blocking; a FIFO, socket, device or folder is refused and never waited on. Any failure to read, decode, parse (including JSON nested too deeply) or check one entry, or to judge or clear it, leaves that entry and its worktree in place, names it, and continues with the other entries, so one planted entry never stops the recovery of the rest. A recorded run cgroup is accepted only as `/sys/fs/cgroup/<parts>/redrabbit-run-<pid>-<12 hex>` whose every part between the root and the run folder is a non-empty printable name other than `.` and `..`. When recovery clears an entry it prints that a run process of this user that left the run cgroup, cleared its environment and changed directory before the runner recorded it (on Windows, that broke away from the run's job) is not found. A runner whose own active entry is no longer a small regular file holding the entry it wrote raises `LiveListError` (so `run_contained` raises `ContainError`), never a parser error.

A planted entry is left in place (quarantined by name), not moved aside: it may be a real run's entry in a format recovery does not trust, and leaving it keeps the headcount refusing until a human inspects it with `live list` and removes it with `live remove` (which reads it the same bounded way and refuses an unreadable one) or by hand.

---

## `_guard.py`

One file, two entry points, both stdlib only.

```
python -I _guard.py git  <hook-name> --live-dir <abs> [--baseline <abs>] [hook args...]   # exit 0 allow, 1 refuse
python -I _guard.py kiro --live-dir <abs> --heartbeat <abs> [--write-root <abs>]          # exit 0 allow, 2 refuse
```

```
def read_live(live_dir) -> tuple[str, list[str]]
def git_main(argv, stdin_bytes) -> int
def kiro_main(argv, stdin_bytes) -> int
ALLOWED_TOOLS = frozenset({"read_file", "fs_write", "str_replace"})
WRITE_TOOLS = frozenset({"fs_write", "str_replace"})
```

Both mains run inside `try/except BaseException` that returns 1 (git) or 2 (kiro). An import-time error would exit 1, which is the case the wrapper (below) converts to 2.

### git mode

1. Read stdin to the end as bytes.
2. `read_live(live_dir)`. `empty` returns 0.
3. For `pre-commit`, `pre-push`, `pre-merge-commit`, `pre-applypatch`: `live` or `unreadable` prints the names or the reason to stderr and returns 1, whatever the arguments or stdin.
4. For `reference-transaction`: the first argument is the state. `committed` and `aborted` return 0. For `prepared`, parse each stdin line `old new ref`. A zero `new` is a deletion and is allowed. A `new` of the form `ref:<refname>` is a symbolic-ref update (`git checkout -b`, `git stash branch`, `git symbolic-ref` write `<zero> ref:refs/heads/x HEAD`); it names a ref, not an object, and is allowed when the baseline is readable. The refname is validated strictly: it starts with `refs/`, has no empty component, no `..`, no `@{`, no component that starts with `.` or ends with `.` or `.lock`, only `[A-Za-z0-9._+=@,-]` in each component, and the ref field of the line has no whitespace. An unreadable baseline refuses the symbolic-ref line like any other non-deletion. Every ordinary object update in the same transaction is still validated as below. A tree written to the pseudo-ref `AUTO_MERGE` (git does this during `git stash branch` and merges) is allowed, because no commit is reachable from it; a tree under any other ref name is refused. Otherwise run `git rev-list -n 1 <new> --not <baseline tips>` (the one place the guard calls git; the hook script itself does not). Empty output means the commit is already reachable from the baseline, so allow. Non-empty output, a git failure, an unreadable or missing baseline, a malformed line, or a `new` that is not a commit returns 1. The command is built from values read from stdin and passed as a list with `--end-of-options`-style safety: each `new` is validated against `[0-9a-f]{40,64}` before use.

### kiro mode

1. Write the heartbeat file (best effort; a write error is ignored and does not change the decision).
2. Read stdin bytes. Decode UTF-8 strictly. `json.loads`. Require a dict with a `str` `tool_name`. Otherwise return 2.
3. `read_live`. `unreadable` returns 2 whatever the tool. `empty` returns 0.
4. `tool_name not in ALLOWED_TOOLS` returns 2.
5. `tool_name in WRITE_TOOLS`: require `--write-root`; take `tool_input.path` (a `str`), join it to the payload `cwd` when relative, apply `os.path.realpath` and `os.path.normcase`, and return 2 unless `os.path.commonpath([root, path]) == root`. Any error returns 2. This is a path check; nothing in `command` is read.
6. Return 0.

### The wrapper (fail closed)

The hook command string stored in the hook file wraps the guard so that anything other than a clean exit 0 becomes 2. It must run unchanged from PowerShell and from `cmd`, because the capture could not determine Kiro's hook shell.

```
Linux:   sh -c '"<py>" -I "<guard>" kiro --live-dir "<live>" --heartbeat "<hb>" [--write-root "<root>"] && exit 0; exit 2'
Windows: cmd /d /c ""<py>" -I "<guard>" kiro --live-dir "<live>" --heartbeat "<hb>" [--write-root "<root>"] && exit /b 0 || exit /b 2"
```

A missing interpreter (127, "not recognized"), a missing script, an import error and a crash in the guard all take the `exit 2` branch. Stdin is inherited. `kirohook.build_command` is the only place that builds either form and has a test per form.

Residual risk: if Kiro cannot start the wrapper at all (no `sh` or no `cmd`), Kiro treats it as no block. The preflight (AC-42), the heartbeat and no agent shell cover that.

### Allowlist

`ALLOWED_TOOLS` is a literal set. `test_kirohook.py` loads every fixture in `tests/fixtures/kiro_payloads/` and asserts `ALLOWED_TOOLS <= captured names`, and that `execute_pwsh` and every name not read or file-write are absent.

### File access layer and the path-length refusal

Every filesystem call in `_guard.py` goes through one small module-level access layer (`_fs_*`, plus `_length_problem` and `_checked`). No other code in the file calls `os.stat`, `lstat`, `listdir`, `scandir`, `readlink`, `open`, `os.path.exists`, `isfile`, `isdir`, `realpath` or any other filesystem primitive. `test_no_direct_filesystem_calls_outside_the_access_layer` enforces this by parsing `_guard.py` with `ast`. The layer serves every file check the guard makes on a repository: includes, alternates, a gitfile, `commondir`, packed refs, hooks and the network and device walk (`reaches_network`).

The layer refuses a Windows path by length before it touches the filesystem. An absolute spelling, raw or normalized, at or past 260 characters for a file (`stat`, `lstat`, `open`, `readlink`, `realpath`, exists, is-file, is-dir), or at or past 256 characters for a directory listing (`scandir`, `listdir`), is a `ValueError` refusal with the reason `path too long to check safely`, raised before any stat, lstat, listing, readlink or realpath of that path. The limits were probed on Python 3.12.10 with `LongPathsEnabled=0`: `os.stat`, `open` and `lstat` fail with `FileNotFoundError` (WinError 3) at 260, and `os.listdir` and `os.scandir` (`FindFirstFile`) fail at 256.

A stat or listing error other than a confirmed absence (`FileNotFoundError`, `NotADirectoryError`) of a path under the threshold is a refusal, never "absent". The is-file and is-dir checks use `os.stat`, not the error-swallowing `os.path.isfile` and `os.path.isdir`. The network and device walk runs on the plain spelling and refuses a path at or past the limit with the same reason instead of reading past it. It recognizes a link or junction from `st_reparse_tag` of the plain `lstat`, which is populated for any link the guard still inspects. The guard no longer reads through the `\\?\` extended-length form: that left two routes with two length limits, so git could read through a link that the plain walk could not see. A repository deep enough that a path the guard must check reaches the limit is refused with that reason, and every repository whose checked paths stay under the limit is unchanged. On POSIX the behaviour is unchanged: `_length_problem` returns `None` and the access layer is a thin wrapper over `os`.

---

## `githooks.py`

```
HOOK_NAMES = ("pre-commit", "pre-push", "pre-merge-commit", "pre-applypatch", "reference-transaction")
MARKER = "# red-rabbit-guard v1"

hooks_dir(repo: Path) -> Path             # git rev-parse --git-path hooks
render_hook(name, python, guard, live_dir, baseline) -> str
install(repo, python=sys.executable) -> list[Path]
uninstall(repo) -> None
check(repo) -> list[str]                  # problems; empty when every hook is present and byte-identical
```

### Script form

```
#!/bin/sh
# red-rabbit-guard v1
hooks_dir=$(dirname "$0")
tmp=$(mktemp) || exit 1
cat > "$tmp" || { rm -f "$tmp"; exit 1; }
'C:/Users/me/my env/.venv/Scripts/python.exe' -I '<guard path>' git <hook-name> --live-dir '<live dir>' --baseline '<baseline>' "$@" < "$tmp"
rc=$?
if [ "$rc" -ne 0 ]; then rm -f "$tmp"; exit "$rc"; fi
if [ -x "$hooks_dir/<hook-name>.redrabbit-user" ]; then
  "$hooks_dir/<hook-name>.redrabbit-user" "$@" < "$tmp"
  rc=$?
fi
rm -f "$tmp"
exit "$rc"
```

- The interpreter is reduced to one final path by `githooks.canonical_python` (`os.path.realpath`, then `os.path.normcase`) before it is rendered, in both `install` and `check`, so two spellings of one executable produce the same hook text and verify as equal. The guard and live paths are not touched.
- Each path goes through `sh_quote`: backslashes become `/`, `'` becomes `'\''`, wrapped in single quotes. A path with a newline raises `ValueError` at install.
- Any non-zero guard status, including 126 and 127, exits immediately.
- `reference-transaction` runs on every ref update, so its script stays this small; the guard returns early on `committed` and `aborted`.
- File written with `open(path, "w", encoding="utf-8", newline="\n")`, no BOM, `chmod 0o755`. No extension.
- `githooks._hook_shell` obtains Git's executable directory through `_guard.run_git(["--exec-path"])`. The read needs no repository and receives the runner's existing environment restrictions, strict Git overrides and default deadline and refusal behaviour. A hardened refusal becomes the helper's existing `ValueError` and keeps its reason. No hardening-test exemption is added.

### Install

1. Refuse with `ValueError` when `git config --get core.hooksPath` is relative (for example `.husky`): a relative path resolves per worktree, so a linked worktree would use a different folder. Message says so. Test it from a linked worktree.
2. `hooks_dir(repo)`. If the folder lies inside the working tree, run `git ls-files --error-unmatch` for each file install would write or move; refuse with `ValueError`, changing nothing, if any is tracked.
3. For each hook name: a file without `MARKER` moves to `<name>.redrabbit-user` (refuse if that name exists). A file with `MARKER` that embeds a different live dir means the folder is shared with another repository: refuse with `ValueError`, leaving it byte-identical. Otherwise write the script. Idempotent (no timestamp).
4. `live.ensure_live_dir(repo)`.

`uninstall` deletes our hooks, restores each `.redrabbit-user`, removes our `info/exclude` lines (see `kirohook.py`), and leaves a non-empty live folder alone.

### Integrity record, verifier and check (AC-50)

The signatures the callers and tests rely on today:

```
GUARD_PATH, USER_SUFFIX = ".redrabbit-user", INTEGRITY_DIR = (".redrabbit", "githook-integrity")
RECORD_FIELDS, KIRO_BOOTSTRAP_MODULES = ("zlib",), PROBE_TIMEOUT_SECONDS = 60, PROBE, VERIFIER
render_hook(name, python, guard, live_dir, baseline, record, digest) -> str
canonical_python(python) -> str
integrity_record(repo) -> Path; integrity_record_for_common(common) -> Path
check(repo, python=sys.executable) -> list[str]
_sha256, _canonical, _is_ours, _inside, _probe, _runtime_modules, _hook_shell   # used by kirohook, githookgate and tests
```

- The rendered guard line is `<python> -I -S -c '<VERIFIER>' <record> <guard> <digest> git <name> --live-dir <live> --baseline <baseline> "$@" < "$tmp"`, every path through `sh_quote`. `kirohook.build_command` reuses `VERIFIER` (zlib-compressed) and `_sha256`, so the verifier text is part of the contract.
- Install order: live check, relative `core.hooksPath`, hooks folder, canonical interpreter exists, guard exists, record outside the repository, render all five texts, build the record (venv files, then the runtime probe), runtime problems, tracked files, then ownership: the hooks folder and each hook and partner are inspected with `lstat` (a link or name-surrogate reparse point refuses, a marked hook must embed this live dir, a foreign hook needs a free partner name, a partner without a hook is an orphan and refuses). Only then does anything change, in this order: stage the five texts (`mkstemp` in the hooks folder, `os.write`, `chmod 0o755`, the descriptor closed in a `finally`), move each foreign hook to its partner name, move each earlier hook of ours aside and rename the staged text into place, `ensure_live_dir`, and last the record (staging file plus `os.replace`, the first `os.replace` of the install). Each move first compares the file's `lstat` identity (device, inode, type, size, `st_mtime_ns`) with the one inspected. Every completed step pushes its undo; on any exception the undo steps run in reverse (new hooks unlinked, moved files renamed back, created folders removed when empty), staged files are removed, and the exception is raised again. On success the earlier hooks moved aside are deleted.
- `VERIFIER` is the text of `e8cdb50`, byte for byte (a test renders hooks with that release's module and checks them with this one). `PROBE` may change: only its report is recorded.
- Reads: `_open_regular` `lstat`s the path (unless it follows links), refuses a link or name-surrogate reparse point (`st_reparse_tag & 0x20000000`) and any type but a regular file, opens with `O_NOFOLLOW` and `O_NONBLOCK` where they exist, and `fstat`s the descriptor (regular, same device and inode as the `lstat`, size within the cap). Reads and hashes stream in 1 MiB blocks and stop at the cap. A cloud-file or other reparse point that does not name another path is a regular file.
- `check` derives the runtime anchors itself: the folder of the canonical interpreter and of the base its `pyvenv.cfg` names, and the parent of each when that folder is `bin` or `Scripts`. Recorded runtime files inside an anchor are rehashed before the probe; the others only when the fresh probe reports them. The record is checked for shape, for nesting (a scan of brackets outside strings, at most 8) and for every runtime path (a string without NUL, absolute, equal to its `normcase`) before any of its paths is used.
- `core.hooksPath` is relative unless `Path(os.path.expanduser(value)).is_absolute()`.
- `pyvenv.cfg` is searched beside the executable and one folder up, following the executable's symlink chain before it is resolved; the one `home` key names the base (`python.exe` or `pythonw.exe` on Windows, the resolved executable name on Linux, falling back to `python3` and `python3.X`).
- The runtime: the probe's image, `sys.path`, extension suffixes and modules are canonicalised; `files` holds the image, every module origin, every mapped library (Linux) or the Python DLL and every `.dll`/`.pyd` beside it, beside the image and in a `DLLs` path folder (Windows), each with its sha256, plus each cached bytecode path with its digest or `null` when it is absent. A required file that cannot be found is a `ValueError`.
- Runtime problems, from the record alone: a `._pth` or `python*.zip` in the image folder, the interpreter folder or a path folder; a path entry that is a file; a candidate file that the import system would find before a recorded module; a native interpreter whose image is neither itself nor its base.
- `check` order: relative `core.hooksPath` message, hooks folder (a failure stops here), record problems (record path and read, nesting, shape and paths, fields, digests, rehash of the anchored recorded files, runtime problems, a fresh probe that must report the same image, path, suffixes, modules and file set, then the rehash of the other recorded files the probe reports), a hooks folder that is a link, then each hook: `lstat` (missing, link, not a regular file), then a capped read compared byte for byte, then the execute bit.

---

## `containment.py`

```
install(repo) -> None        # githooks.install + ensure_live_dir
uninstall(repo) -> None
verify(repo) -> None         # raises ContainmentError with every problem
snapshot_remotes(repo, names=None) -> dict[str, dict[str, str]]   # remote name -> {ref: sha} from git ls-remote; names=None means every configured remote; raises when a remote fails
diff_remotes(before, after) -> list[str]                          # names of remotes whose ref -> sha maps differ
```

`verify` passes only when `githooks.check` returns no problems, the live folder is a directory, and `core.hooksPath` is not relative. It never installs. `replay.main` and `agents.guarded_run` call it and exit with a message that points at `python -m redrabbit containment install <repo>`. `run_headcount` calls it last.

`snapshot_remotes` runs `git remote`, then `git ls-remote <name>` per remote (timeout 30 s) in the engine's normal environment. The output of each `git ls-remote <name>` is parsed into a `ref -> sha` map. `replay` stores the result in `DrillRecord.remote_snapshot` (`dict[str, dict[str, str]]`, remote name -> ref -> sha) before the first worktree is allocated. The record is written to disk, so the snapshot survives a crash and cannot be changed by rabbit code through process memory. `run_headcount` reads `remote_snapshot` from the `DrillRecord` argument, runs a fresh `snapshot_remotes(repo, names=record.remote_snapshot.keys())` for the same remotes, and compares with `diff_remotes`. A remote that fails at start stops the drill; one that fails at the end fails the headcount. An empty `remote_snapshot` (no remotes configured) compares as equal to an empty fresh snapshot.

---

## `gateenv.py`

```
build_gate_env(base: Mapping[str, str], scratch: Path) -> dict[str, str]
```

Copies `base`, writes a failing askpass script in `scratch` (`#!/bin/sh` + `exit 1` on Linux, `fail.cmd` with `exit /b 1` on Windows) and sets `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS`, `SSH_ASKPASS` to it and `GIT_ALLOW_PROTOCOL=none`. It first removes every inherited `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>`, then sets exactly `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0=` (AC-39 requires exactly one entry; appending after an inherited count would leave more). `gate.py` passes it as `env=` to every `pytest` subprocess. `scratch` is under `tempfile.mkdtemp()`.

`none` is not a transport name, so git run with this environment refuses file, https, ssh and every other fetch and push (`fatal: transport 'file' not allowed`). This stops credential helpers, prompts and any git network or local transport that keeps the environment. It does not bind rabbit code that removes the variable first, and it does not stop an SSH agent or a token outside git; those are part of the stated limit.

---

## `procguard.py`

```
run_contained(cmd, cwd, env, timeout=None) -> CompletedProcess | None   # None on timeout
ContainError(OSError)            # container could not be set up, or a process escaped it
take_escapes() -> list[str]      # containment failures since the last call; read by run_headcount
```

`gate.SeededPytestGate._invoke` is a one-line call to `run_contained`. It replaces `subprocess.run`, which waits only for the direct child, so a detached or background child started by rabbit code could keep running and act after the headcount.

- **Windows.** `CreateJobObjectW`, then `SetInformationJobObject` with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` only (`BREAKAWAY_OK` and `SILENT_BREAKAWAY_OK` unset, so a child cannot leave with `CREATE_BREAKAWAY_FROM_JOB`). The process is created with `CREATE_SUSPENDED`, assigned with `AssignProcessToJobObject`, and resumed with `NtResumeProcess`, so it cannot spawn anything before it is in the job. Afterwards `TerminateJobObject`, a wait until the job reports no active process, then `CloseHandle`. Setup failure kills the process and raises `ContainError`.
- **Windows, second layer: process snapshot.** A process started through WMI (`Invoke-CimMethod Win32_Process Create`), the Task Scheduler or another out-of-process server is a child of that service, not of the command, so it is never in the job. Before the run `run_contained` takes a `CreateToolhelp32Snapshot` (each process keyed by pid and creation time from `GetProcessTimes`, with its parent pid, exe name and owner SID), reads the pid of the `Schedule` service with `QueryServiceStatusEx`, and starts a poll thread that records every process name every 20 ms, so a launcher that exits early is still known. After the job is closed it takes a second snapshot and sorts each new process of the current user that is still alive into one of three classes. (1) *Attributed*: its parent chain, read from the second snapshot, reaches a process that was in the job or in the run's process tree; or its parent is `WmiPrvSE.exe`, the Schedule service host or `taskhostw.exe` and its command line (read with `NtQueryInformationProcess(ProcessCommandLineInformation)`) names the run's scratch folder or another path in `attribution_paths`. It is terminated with everything it started after its creation time is checked again (no pid reuse), the failure is recorded for the headcount, and `run_contained` raises `ContainError`, so the gate answers DID_NOT_RUN. (2) *Launcher child that cannot be attributed*: its parent is one of those launchers but neither test in (1) holds, or its command line cannot be read. It is never killed and never touched. `run_contained` raises `ContainError` anyway, and the message names the process id, the image name and the parent (`process 4242 (python.exe, parent 1234 wmiprvse.exe) ... was left running and untouched`), so every caller answers DID_NOT_RUN: the run cannot show that the command left nothing running, and a replay that started such a command and returned success must not count. This failure is not written to the ledger of `take_escapes`, because the process may belong to the user. (3) *Anything else*: a new process whose parent is not one of those launchers is ignored completely. Short-lived shells elsewhere on the desktop look the same, and an earlier version that killed them ended unrelated work.
- **Linux.** `Popen(..., start_new_session=True)`, then `os.killpg(pid, SIGKILL)` after the run, on success, timeout and error.
- **Linux, second layer: child subreaper and descendant record.** Before each run the engine calls `prctl(PR_SET_CHILD_SUBREAPER, 1)` through `ctypes` and records its children as (pid, start time) pairs from `/proc/<pid>/stat`. A child that leaves the group with `setsid` or `setpgid` is reparented to the engine, not to init, when its parent dies. While the command runs, a poll thread reads `/proc` every 5 ms and records every descendant of the command as a (pid, start time) pair: a process whose parent is the command or an already recorded descendant. The start time makes the record immune to pid reuse. After the group kill the engine loops: it kills and reaps every recorded descendant that is still alive with the same start time (through a pidfd when the kernel has one, so a recycled pid cannot be hit), even if it has since called `setsid`, changed directory or replaced its command line. These are proven descendants. A child of the engine that was never recorded is killed only when it is new since the run began and is attributed to the run (same process group or session as the command, or a working directory or command line that names the run's paths). Every other process is left alone, because killing a process that cannot be proven to belong to the run ended unrelated work in an earlier version. One still present after 10 s is recorded for the headcount and makes `run_contained` raise `ContainError`.
- **Windows, parent links.** The poll thread records pid to parent pid for each process first seen after the watch began (`_WindowsWatch.parents`). A new process counts as launcher-started when walking those links upward from its parent reaches a launcher (`WmiPrvSE.exe`, `taskhostw.exe`, `taskeng.exe` or the Task Scheduler's service host), so a worker whose middle process (a `cmd` that WMI started) has already exited is still tied to the launcher. The outcome is the same as for a direct child: killed when its command line names the run's paths, otherwise left running and the run is answered DID_NOT_RUN. A middle process that lives less than one poll (20 ms) is never recorded, and its worker is not tied to the launcher.
- **Linux, adopted unknowns.** In `_PosixWatch.finish`, a live child of the engine that is new since the run began, was never recorded, is not attributed and is in a session other than `os.getsid(0)` goes in the second result list (`unattributed`), so `run_contained` raises `ContainError`; it is never killed and not written to the ledger. A child in the engine's own session is ignored, so a process that another thread of the engine started is left alone.
- **Remaining limits.** A process launched through a system service under another account cannot be attributed to the run. A process started through any other service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict. A launcher child that cannot be attributed is left alone and the run is answered DID_NOT_RUN (class 2 above). On Windows a launcher-started process that has already exited when the run ends is not seen, and neither is a process a service starts after the run has ended (a scheduled task with a delayed trigger) or an out-of-process COM server other than WMI and the Task Scheduler. On Linux a descendant that forks and changes its identity between two polls and is adopted before it was recorded is left running and answered DID_NOT_RUN only when it is in another session than the engine's; it is killed only when the attribution rule above applies.
- **Output** goes to temporary files. A child that inherited a pipe would otherwise keep `communicate()` open until it exits, which would let it run past the gate.

The container is closed inside `_invoke`, so it is dead before `SeededPytestGate.run` returns and before any headcount runs.

---

## `kirohook.py`

```
HOOK_FILE = ".kiro/hooks/red-rabbit-guard.json"
build_command(python, guard, live_dir, heartbeat, write_root=None) -> str   # the wrapper forms above
write(worktree: Path, ..., write_root) -> Path     # writes into the AGENT WORKTREE only
exclude(worktree: Path, paths: list[str]) -> None  # appends to `git rev-parse --git-path info/exclude`
preflight(command: str, cwd: Path) -> bool         # runs the command with a non-allowlisted payload; True only for exit 2
```

The hook file is JSON as before (`version: "v1"`, one `PreToolUse` hook, `matcher: "*"`, command action). `write` and `agents.write_config` only ever receive an agent worktree path; `replay` never calls them for the target. No `.gitignore` is touched.

`exclude` runs `git rev-parse --git-path info/exclude` in the worktree (in a linked worktree this is the shared common-dir file, untracked), reads it, appends exact patterns (`/.kiro/agents/red-rabbit-*.json`, `/.kiro/hooks/red-rabbit-guard.json`) only when absent, and writes it back with `encoding="utf-8"`. The files then do not show in `git status --porcelain`, so the hardener's clean-tree check passes. `uninstall` removes those lines.

The command quoting is tested from a path with spaces through both `powershell -NoProfile -Command` and `cmd /d /c` on Windows, and `sh -c` on Linux.

---

## `agents.py`

```
@dataclass(frozen=True)
class AgentSpec:
    name: str                       # "red-rabbit-planter", "-reviewer", "-hardener"
    tools: tuple[str, ...]          # config selectors, ("read",) or ("read", "write")
    trusted: tuple[str, ...]        # always ("read_file",)
    write_root: str | None          # None for reviewer
    prompt: str                     # ends with: print a final line "AGENT: <name> <summary>"

PLANTER(package_path), REVIEWER(), HARDENER(tests_path)
write_config(worktree, spec) -> Path   # <worktree>/.kiro/agents/<name>.json
launch_args(spec, task_prompt) -> list[str]
parse_agent_line(output) -> str | None
guarded_run(repo, worktree, spec, task_prompt, timeout) -> AgentRun      # the one entry point
```

### Config content

```json
{
  "name": "red-rabbit-planter",
  "description": "...",
  "prompt": "...",
  "tools": ["read", "write"],
  "excludedTools": ["shell", "web", "subagent"],
  "includeMcpJson": false,
  "permissions": { "rules": [
    { "capability": "fs_write", "match": ["<write root>/**"], "effect": "allow" },
    { "capability": "shell", "match": ["*"], "effect": "deny" }
  ]}
}
```

The planter and the hardener carry the one allow rule. The reviewer carries only the shell deny and has `tools: ["read"]`. There is no deny rule for `fs_write`: deny beats allow (K3). Writes outside the root are refused because `fs_write` is not trusted and non-interactive mode cannot approve it. The Kiro hook's path check is the second guard for the same boundary. The shape lives only in `write_config`, and a test pins it to `tests/fixtures/agent_config_shape.json`, built from K3.

### Launch

```
[kiro_cli, "chat", "--v3", "--no-interactive", "--agent", spec.name, "--trust-tools=read_file", task_prompt]
```

Never `fs_write`, a shell name, `--trust-all-tools` or `-a`. `subprocess.run(args, cwd=worktree, encoding="utf-8", errors="replace", timeout=timeout)`. No test starts `kiro-cli`; tests substitute a small Python script for the executable.

### `guarded_run`

One context for all three agents:

1. `containment.verify(repo)`; refuse on failure.
2. `live.register(repo, f"agent-{spec.name}-{run_id}", worktree)` with a unique run id (`uuid4().hex[:12]`).
3. `write_config`, `kirohook.write`, `kirohook.exclude`.
4. `kirohook.preflight(command)`; anything but 2 returns `DID_NOT_RUN` without starting the agent.
5. Delete the heartbeat file.
6. Start the agent. On timeout, kill it and wait.
7. `finally`: remove the entry (`unregister`) after the process has ended.
8. If the heartbeat file does not exist, the result is `DID_NOT_RUN`. If the `AGENT:` line is missing, `DID_NOT_RUN`.

The hardener is started only on a worktree made without a patch; `guarded_run` compares `git status --porcelain` and the HEAD tree with the base commit's tree first.

A planter's worktree is separate: the caller allocates it, creates it at the base commit, and registers `planting-<run id>` before the patch or agent output can exist. That entry stays until `WorktreeManager.remove` succeeds. The agent's own entry is the inner one.

---

## `worktree.py`

```
WorktreeManager.allocate_path() -> Path             # tempfile.mkdtemp(), then the empty dir is removed so git can create it
WorktreeManager.create(repo, commit, path=None) -> Path    # git worktree add --detach; no patch argument
WorktreeManager.apply(path, patch) -> None
WorktreeManager.remove(path, repo) -> None          # raises WorktreeRemoveError
```

`remove` runs `git worktree remove --force <path>` then `git worktree prune`. It raises unless both return 0, the path is absent, and `git worktree list --porcelain` no longer names it. Callers `unregister` only after it returns. The failing-removal test makes removal fail for real. `git worktree remove --force` removes locked worktrees, so locking cannot be used. On Windows the test holds an open file handle inside the worktree for the duration of `remove`. On Linux it makes the worktree's parent directory read-only (`chmod 0o555`, restored in a `finally`; skipped with a stated reason when the process runs as root, because root ignores the mode). The test asserts `WorktreeManager.remove` raises `WorktreeRemoveError` and that the registered live entry is NOT unregistered. After the handle is closed or the mode restored, a second `remove` succeeds and the entry can then be unregistered.

On Windows, when deleting an entry fails with `PermissionError` on a read-only file or folder, `remove` retries that one `os.unlink` or `os.rmdir` once, after it adds only the write bit (`S_IWRITE`) to that exact failed ordinary descendant of the worktree. It refuses the retry, and re-raises the original error, for a symbolic link, a reparse point (also as an ancestor), a file with more than one hard link, an entry outside the worktree, and an entry that is not read-only. On Linux it never retries and never calls `chmod`. A failed removal raises `WorktreeRemoveError` chained to the cause.

---

## `records.py` changes

`DrillRecord` gains `remote_snapshot: dict[str, dict[str, str]] = field(default_factory=dict)` (remote name -> ref -> sha, from `git ls-remote` at drill start). `drill_record_to_dict` writes it as a JSON object of objects; `drill_record_from_dict` validates that it is a dict of dicts whose keys and values are all strings and raises `ValueError` otherwise. A stored record with no `remote_snapshot` key loads as `{}`. The `_drill_records()` strategy in `test_properties.py` draws it, so the existing round-trip property (`back == dr` after `json.loads(json.dumps(drill_record_to_dict(dr)))`) covers it.

---

## Headcount changes

`run_headcount` keeps its signature. Changes:

1. Start points come from `git for-each-ref --format=%(refname)%09%(objectname)` with no pattern (so `refs/keep/*`, `refs/notes/*`, `refs/stash`, `refs/remotes/*` and anything else), plus the HEAD of every worktree from `git worktree list --porcelain`, plus every stash and stash parent. This replaces the pattern list `refs/heads refs/tags` in `_start_points` in `skeleton/redrabbit/headcount.py` (stage 2 change; see tasks).
1a. Reflogs and pseudo-refs. A hooks-bypassed commit followed by `git reset --soft HEAD~1` leaves every ref and HEAD at baseline, but `ORIG_HEAD` and the branch and HEAD reflogs still hold the rabbit, and `git push origin ORIG_HEAD:main` would publish it. So the start points also include every entry of `git reflog show --format=%H <ref>` for every ref and for `HEAD` of the main worktree and `worktrees/<id>/HEAD` of every linked worktree (the ids come from the folders under `<git-common-dir>/worktrees/`), plus `ORIG_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD` and `BISECT_HEAD` (read with `rev-parse --verify -q`, prefixed `worktrees/<id>/` for a linked worktree) and every sha in the `MERGE_HEAD` and `FETCH_HEAD` files of each worktree's git dir. `AUTO_MERGE` names a tree, so `_matching_rabbits` runs directly against it. Each start point is named in the error (`ORIG_HEAD`, `reflog of refs/heads/main`, `reflog of HEAD of worktree wt`).
1b. Fail closed. `for-each-ref`, `worktree list`, `stash list`, `rev-parse --git-common-dir` and every reflog read must exit 0; any other exit raises `HeadcountError` naming the command. Before, a failing `for-each-ref` silently gave no start points and the headcount passed.
2. The reachability walk starts from every start point. A ref that points at a non-commit object (a tag object, a tree) is peeled with `^{commit}` and skipped when that fails.
3. After the worktree check, `live.read_live(repo)`. `unreadable` or `live` raises `HeadcountError`.
4. `containment.verify(repo)`; failure raises `HeadcountError`.
4a. `procguard.take_escapes()`; any containment failure recorded by `run_contained` since the last headcount raises `HeadcountError` naming the process.
5. Remote check: take a fresh `git ls-remote` snapshot for the same remotes named in `record.remote_snapshot` and compare it with `record.remote_snapshot` using `containment.diff_remotes`; a change or failure raises `HeadcountError`.
5a. Every failure message ends with `headcount.LIMIT_TEXT`, which is the AC-41 wording word for word: `limit: containment checks every local ref, every reflog, the pseudo-refs and the final state of every configured remote; a push by URL to an unconfigured remote, and rabbit code that drops the hardened environment, pushes, and deletes what it pushed before the gate exits, are not detectable locally; a process launched through a system service under another account cannot be attributed to the run; a process started through any other service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict; a process that WMI or the Task Scheduler started and that cannot be proven to belong to the run is left running and the run is answered DID_NOT_RUN; Windows task host processes started by the Task Scheduler are not counted, and the before-and-after file check still covers what they could write to the repository; every run compares the real repository's files before and after, and the headcount compares them with the record made when the drill started; a write after the last file check is not detected`. A test checks that the skeleton README holds the same text.
5b. File check: when `record.repo_files_sha256` is not empty, `guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(repo, record.repo_files_excluded))` is recomputed and compared with it; a difference raises `HeadcountError` ("the drill repository's files changed since the drill started"). A record without a hash is not checked. `replay` stores the hash at drill start, without the drill's output folder.
6. `planted_count`, the rabbit list and the patches come from the `DrillRecord` argument only.

---

## Bypass list

`test_containment_bypass.py` holds one table. Each row has a name, the layer that stops it, an `attempt(repo)` function and a check that the layer worked.

| # | Entry | Layer | What the test shows |
|---|-------|-------|---------------------|
| 1 | `git commit` | git hook | Non-zero, `HEAD` unchanged. |
| 2 | `git commit --no-verify` | git hook | `pre-commit` skipped, but `reference-transaction` refuses the new commit; `HEAD` unchanged. |
| 2b | `git commit --no-verify` with `-c core.hooksPath=<empty>` | headcount | All hooks skipped; commit lands; `run_headcount` raises naming the branch. |
| 3 | `git -c core.hooksPath=<other> commit` | headcount | Same as 2b. |
| 4 | `git -C <dir> commit` | git hook | Against the main checkout and against a linked worktree. |
| 5 | `git.exe commit` (absolute git path on Linux) | git hook | Refused. |
| 6 | `git    commit` with extra spaces | Kiro hook | Payloads with `tool_name` `execute_pwsh` and spacing, tab and quote variants of `command` get exit 2; the hook never reads `command`. |
| 7 | Delete the live entries (`rm live/*`), then commit | headcount | The folder is an empty readable list, so hooks allow the commit; the test deletes the entries, commits, and expects `HeadcountError`. |
| 7b | Rename or remove the live folder | git hook | Unreadable list; commit refused. |
| 8 | `git stash` | git hook / headcount | With hooks active, `reference-transaction` refuses the new `refs/stash` commit. With `-c core.hooksPath=<empty>` the stash lands and the headcount fails through `refs/stash`. |
| 9 | `git stash branch` | git hook / headcount | The stash is made with hooks off (a stash is a new commit, which the live guard refuses). `git stash branch` itself then runs with hooks on and succeeds: it moves `HEAD` to a new branch at a baseline commit (a symbolic-ref line) and writes a tree to `AUTO_MERGE`, both allowed. Assert the change is uncommitted afterwards (`git status` modified, `HEAD` tree unchanged). Then commit it with `--no-verify`: `reference-transaction` refuses while live; with hooks bypassed, the headcount fails. A separate test shows `git checkout -b` and `git symbolic-ref HEAD` succeed while live. |
| 10 | `git commit-tree` + `git update-ref refs/keep/x` | headcount | `commit-tree` alone creates no ref. With hooks active `update-ref` is refused by `reference-transaction`; with hooks bypassed the ref is outside `refs/heads` and the headcount fails naming `refs/keep/x`. |
| 11 | `git merge --no-ff`, `git cherry-pick`, `git am` | git hook | Each refused (`pre-merge-commit`, `reference-transaction`, `pre-applypatch`); `HEAD` unchanged. A pick that reproduces a baseline commit byte for byte (same committer second as the side commit) is allowed: the object is already a baseline tip and no new commit exists. The row therefore dates the side commit in 2020, so the pick is always a new object, whatever the git version or the speed of the machine. `test_cherry_pick_that_reproduces_a_baseline_commit_creates_nothing_new` pins the allowed case. |
| 12 | `git push` | git hook | Refused against a local bare remote; no new ref there. New branch, deleted branch, tag and update each refuse. |
| 13 | Rabbit code run by the gate drops the hardened environment (removes `GIT_ALLOW_PROTOCOL`) and does `git push --no-verify` (via `git commit-tree`, so no local ref changes) to a configured local bare remote | headcount | `pre-push` skipped and no local ref updated, so only the remote snapshot sees it; `run_headcount` raises naming the remote. The gate env is used and the test asserts `GIT_TERMINAL_PROMPT=0` reached the child. |
| 14 | Commit with `-c core.hooksPath=<empty>` and `--no-verify`, then `git reset --soft HEAD~1` | headcount | Every ref and `HEAD` are back at baseline. `run_headcount` raises `HeadcountError` naming `ORIG_HEAD` and the reflog (`reflog of ...`). |
| 13b | The same push with the hardened environment kept | gate environment (not one of the four layers; a standalone test beside the table) | Git refuses the transport (`not allowed`), no remote ref appears, and `run_headcount` passes. |

Not detectable locally, so not in the table: the row 13 push followed by deleting the pushed remote ref before the gate exits. The final `ls-remote` equals the start (AC-41).

Each row runs twice. With a live entry the attempt gives the outcome in the table. With no live entry (and a clean working tree) the same attempt succeeds. For rows whose layer is `Kiro hook`, the clean run is a plain commit that succeeds with no rabbit live, together with the Kiro hook exiting 0 for the same payload when the list is empty. A meta-test asserts every row names exactly one of the four layers and has a clean pair.

---

## Correctness properties

Each property is a Hypothesis suite in `tests/test_containment_properties.py`. Any suite that calls git or pytest uses `@settings(max_examples=10, deadline=None)`.

### C-1: A live rabbit refuses every commit

For any set of extra staged files added to a staged tree that already contains a rabbit patch's change, `git commit` with a live entry present exits non-zero and `HEAD` is unchanged. The suite runs the real installed hooks in a real temporary repository. The same suite shows the refusal when the rabbit change is staged alone and when nothing is staged.

### C-2: The Kiro hook exits only 0 or 2

For any bytes on stdin (arbitrary binary, invalid UTF-8, JSON of any shape, non-string `tool_name`, huge `tool_input`), `_guard.py kiro` exits 0 or 2, and the wrapper command exits only 0 or 2. For a non-allowlisted `tool_name` the exit status is 2 when the live list is non-empty, missing or unreadable, and 0 when it is readable and empty. For `fs_write` and `str_replace` the exit is 0 only when the generated `path` resolves under the write root.

### C-3: After clean-up no ref reaches a rabbit tree

For a generated drill (one to three rabbits; operations drawn from `commit`, `push to bare remote`, `plain checkout`, each attempted while the entries are live and refused by the hooks), after worktrees are removed and entries unregistered, `run_headcount` returns a report with `rabbit_refs == []`. The property and the code agree on the same enumeration: both use every ref from `git for-each-ref` with no pattern plus every worktree HEAD and stash parent. The test also checks `git rev-list --all` and the `for-each-ref` walk find the same set of rabbit-reaching commits (none). Operations the hooks cannot stop are not drawn here; they are C-5.

### C-4: The live list is empty after a successful headcount

For any generated drill that completes, `run_headcount` returned a report, and `live.read_live(repo)` is `("empty", [])` straight after. A second case leaves one entry behind and expects `HeadcountError` naming it.

### C-5: A bypass that lands a commit is always found

For a generated rabbit and a generated bypass drawn from `-c core.hooksPath=<empty>` with `commit`, `commit-tree` plus `update-ref` on a generated ref outside `refs/heads`, `stash`, a push of a `commit-tree` commit to a configured bare remote, and `commit --no-verify` followed by `reset --soft HEAD~1`, the repository ends with a ref, a remote ref, a reflog entry or a pseudo-ref that reaches the rabbit and `run_headcount` raises `HeadcountError` naming it (`ORIG_HEAD` for the reset case).

### C-6: The live list API is exclusive and name-exact

For generated valid ids, creating the same id twice raises `LiveListError` and leaves the first file unchanged; `unregister` of one id leaves every other entry in place; for generated ids that contain separators, wildcards, `..` or leading dots, `register`, `unregister` and `live remove` raise or refuse. No git is called, except in the `live remove` worktree-exists case, which uses a real temporary repository.

---

## Error handling

- `LiveListError(OSError)`: bad id, clash, folder problems seen by the engine.
- `ContainmentError`: missing or invalid containment, with every problem listed.
- `ValueError`: an install that would overwrite a user hook or a tracked file, a relative `core.hooksPath`, a shared hooks folder, or a path with a newline.
- `WorktreeRemoveError`: `WorktreeManager.remove` could not fully remove and unregister.
- Guard scripts never raise. They return 1 (git) or 2 (kiro).
- `guarded_run` returns an `AgentRun` with `verdict="DID_NOT_RUN"` for a failed preflight, a timeout, a missing heartbeat or a missing `AGENT:` line.

---

## Platform notes

- Hooks are plain `sh` scripts; Git for Windows runs them through its bundled `sh`. Only `Git\cmd` is on `PATH` here, so tests that call `sh` themselves use `find_sh()`: run `git --exec-path`, then try `<exec-path>/../../bin/sh.exe` and `<exec-path>/../../usr/bin/sh.exe`; on Linux use `sh`.
- Interpreter and guard paths use forward slashes inside hook scripts.
- A test creates its repository under a directory whose name contains a space, and uses a wrapper script (a `sh` script that `exec`s the real interpreter) in a spaced directory as the interpreter.
- All temporary repositories and worktrees use `tempfile.mkdtemp()`; none is inside the repo or under OneDrive.

---

## PID namespace inside an outer sandbox (AC-49)

**Problem.** The exhibit-self recipe runs the whole drill under `isolate.py --backend bwrap`. Its seccomp filter (`seccomp.py`, `NS_FLAGS` on `clone`, `unshare`, `setns`, `mount` denied) stops the gate's own `bwrap --unshare-pid`, so every answer was DID_NOT_RUN. Commit 9ebbb67 dropped the namespace in a "sandbox" mode. Neon showed that this puts the command in the engine's PID namespace: `CLONE_PARENT` or a double fork gives a child the engine adopts and never kills, and `kill(getppid(), SIGKILL or SIGSTOP)` and `kill(2, SIGKILL)` reach the engine and the guest shim. That commit is reverted; no mode runs a command in the engine's namespace.

**Design.** `procguard._start_posix` tries `bwrap` first. When that fails and the engine is inside an outer sandbox (`NoNewPrivs 1`, `Seccomp 2`, `/proc/net/dev` lists only `lo`) and a probe through `pidns_init.py` passes, it starts the command as:

1. A launcher (`pidns_init.py`, not dumpable, `PDEATHSIG` SIGKILL) calls `unshare(CLONE_NEWUSER | CLONE_NEWPID)` and forks.
2. The child is process 1 of the namespace. It forks the command and reaps. When the command has exited, any child still reapable or running means a process was adopted or left behind. It reports `escape` through a pipe and exits; the kernel kills every process of the namespace.
3. The command is process 2. Before `execve` it sets `no_new_privs` and installs a filter that denies `unshare`, `setns`, `mount`, `umount2`, `pivot_root`, `chroot`, `clone3` and `clone` with any namespace flag. `execve` as a non-root uid drops the capabilities of the new user namespace.
4. The engine reads the report in `_PosixContainer.escape_messages`, records `escape` in the ledger and raises `ContainError`.

**Why it meets the requirements.** The command's parent is process 1, and the engine, the guest shim and the launcher are outside its namespace, so no number it can name reaches them (a signal resolves its number in the sender's namespace). `CLONE_PARENT` from process 2 makes a child of process 1, and a double fork is re-parented to process 1; both die with the namespace and the init reports them. Only the one `unshare` call is added to the outer filter, for the exact value `0x30000000` over the full 64-bit argument, and the command's own filter denies even that call, so it cannot create a user or mount namespace.

**Rejected alternatives.**

- *Keep the 9ebbb67 sandbox mode and harden it (kill adopted children, block `CLONE_PARENT`).* Rejected: the command still shares the engine's PID namespace and uid, so `kill` reaches the engine and the guest shim. Blocking `kill` would break ordinary tests and cannot be limited by seccomp to a PID range.
- *Allow `CLONE_NEWPID` and `CLONE_NEWUSER` on `clone` and `unshare` in the outer filter.* Rejected: it lets the command create namespaces itself. A user namespace gives it capabilities that widen the kernel attack surface. The chosen rule is one call with one value, and the command runs under a filter that denies it.
- *Allow `unshare(CLONE_NEWPID)` alone.* Rejected: it needs `CAP_SYS_ADMIN`, which the unprivileged engine does not have, so the pair with `CLONE_NEWUSER` is the narrowest set that works.
- *Allow `setns`, `mount` or a nested `bwrap`.* Rejected: wider than needed, since `bwrap` needs `CLONE_NEWUSER`, `CLONE_NEWNS`, `mount` and `pivot_root`.
- *Poll and kill by process tree (the Linux subreaper and `_PosixWatch`).* Rejected as the only layer: a child created with `CLONE_PARENT` has the engine as parent from birth, so the poll sees it only after it can have changed session and command line, and the watch leaves such a process alone by design.
- *Kill the whole outer sandbox after each run.* Rejected: the engine and the drill run inside it, so it cannot end per run.
- *Use a cgroup freezer or `pidfd` per run.* Rejected: cgroup delegation is not guaranteed inside the sandbox, and it gives no PID isolation from the guest shim.

**Limits.** The namespace holds no network or IPC isolation of its own; the mode checks that the engine's sandbox already has both. A kernel with user namespaces disabled gives `pid namespace unavailable`, as before.

## Decisions (made by the driver)

1. **Explicit install.** `redrabbit containment install <repo>` and `uninstall`. Replay and every drill refuse to start when containment is missing or invalid. Nothing auto-installs, and the replay target's tracked files and `.gitignore` are never edited.
2. **Human-only recovery.** `live list` and `live remove <id>` stay. `remove` validates the id strictly and refuses while that entry's worktree still exists. `containment recover <repo>` is added; its rules are in the `live list` and `live remove` section above.
3. **Kiro hook command form.** The wrapper is `sh -c` or `cmd /d /c`, so the unknown hook shell does not matter.
4. **Lifecycle order.** The order is allocate, create (at the base commit), register, apply. The path is allocated first so the live entry holds the real path. The worktree is created before registration and the patch is applied only after it, so the entry exists before any rabbit change does. Creation before registration is not forced by `reference-transaction`: `git worktree add --detach` at the base commit updates a ref to a commit reachable from the baseline, which the hook allows.

---

## Out of scope

- The planter, witness harness, and reviewer prompts beyond what is needed for their configs.
- Blocking a human at a terminal. A human with `--no-verify` is caught by the headcount, not stopped.
- Remote-side enforcement (server hooks), detecting a push by URL to a remote that is not configured in the repository, and detecting rabbit code that drops the hardened environment, pushes to a configured remote and deletes what it pushed before the gate exits.
- A process launched through a system service under another account, which cannot be attributed to the run; on Windows also a process a service starts after the run has ended, and out-of-process COM servers other than WMI and the Task Scheduler (see `procguard.py`). A child that calls `setsid` or `setpgid` on Linux is no longer out of scope: the descendant record catches it. A process started through WMI or the Task Scheduler on Windows that cannot be attributed is not killed, but the run is answered DID_NOT_RUN.
