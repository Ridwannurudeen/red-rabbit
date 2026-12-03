# Implementation Plan: Census

## Overview

The implementation is Python 3.12 and follows `requirements.md`, which is the single normative source, and `design.md`, which refines it into modules, signatures and properties. All new code goes in the new package `apps/guarddrill/guarddrill/census/`. All new tests go in the new folder `apps/guarddrill/tests/census/`. The only entry point is `python -m guarddrill.census`. Dispatcher integration (`python -m guarddrill census`) is deferred to a separately approved post-merge integration spec and is not part of this plan.

Groups 1 to 5 are run by the Kiro session. Group 6 is run by the Driver (the maintainer, in WSL) and never by the Kiro session or the test suite.

Rules for every task:

- Python standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Install or upgrade nothing.
- Every `open()` and every file write passes `encoding="utf-8"`. Subprocesses use argument lists (never `shell=True`) with `encoding="utf-8", errors="replace"`. Write files as UTF-8 without a byte order mark.
- Windows 11 with PowerShell and Linux must both work, except the sandbox itself (`bwrap`, Linux only).
- No test starts `kiro-cli`. Every Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`.
- Temporary repositories and worktrees go under the system temp directory, never in the repository and never under OneDrive.
- Create no file and edit no file outside `apps/guarddrill/guarddrill/census/` and `apps/guarddrill/tests/census/`. The Off_Limits_Files are listed in the Notes.

## Tasks

### 1. Package, constants, vocabularies and list parsing

- [x] 1.1 Create the `guarddrill.census` package with constants and vocabularies
  - Create `apps/guarddrill/guarddrill/census/__init__.py` with all Census_Constants (`CENSUS_CLONE_TIMEOUT_SECONDS`, `CENSUS_GIT_OP_TIMEOUT_SECONDS`, `CENSUS_SCAN_TIMEOUT_SECONDS`, `CENSUS_MAX_CLONE_BYTES`, `CENSUS_SCRATCH_QUOTA_BYTES`, `CENSUS_MAX_TREE_ENTRIES`, `CENSUS_MAX_TREE_DEPTH`, `CENSUS_MAX_COMPONENT_BYTES`, `CENSUS_MAX_PATH_BYTES`, `CENSUS_MAX_TREE_BYTES`, `CENSUS_TRUSTED_PATH`, `CENSUS_REPO_WALL_CLOCK_SECONDS`, `CENSUS_MAX_CASES_PER_REPO`, `CENSUS_MAX_GUARD_FILE_BYTES`, `CENSUS_RABBIT_TIMEOUT_SECONDS`, `CENSUS_MAX_LIST_ENTRIES`, `CENSUS_MAX_LIST_BYTES`, `CENSUS_MIN_DRIVER_REPOSITORIES`) with the values of the requirements Glossary.
  - Add the vocabularies: Repository_State, the full Reason_Code list (`clone failed`, `clone timed out`, `sha mismatch`, `size cap`, `quota exceeded`, `tree rejected`, `remote state`, `wall clock`, `no guard found`, `containment install refused`, `discovery failed`, `drill failed`, `case cap`, `guard file too large`, `no isolation backend`, `timed out`, `matcher excluded`, `other`), Failure_Class, Named_Failure_Class, Destructive_Class, and `COPYING_LICENCES` exactly as the Glossary lists it (matched case-sensitively; `none`, `NOASSERTION`, `Other`, `-NC-` ids and source-available ids are not members).
  - Add the constant `CENSUS_KIROWEEN_TERMS` (the fixed Kiroween 2026 terms that line 5 of the Driver's `census-notes.md` lists). The file `census-notes.md` is not in the repository: take the terms from the Driver and invent none. Until the Driver supplies them the constant is an empty tuple with a comment that names this dependency.
  - Create `__main__.py` (calls `cli.main`), the folder `README.md` (usage, privacy rules, Driver steps) and `apps/guarddrill/tests/census/README.md`.
  - Imports from `guarddrill` are limited to `discovery`, `isolation`, `isolate`, `binding`, `catalogue`, `model`, `record`, `readings`, `textutil`, `guardmap` and `credentials`. The only `redrabbit` import is `containment`. Add no entry to `python -m redrabbit`, no script to a `pyproject.toml` and no Engine edit.
  - _Requirements: 1.12, 5.1, 5.2, 14.1, 14.2, 14.4, 16.7, Glossary (Census_Constants, Reason_Code, Copying_Licence, Kiroween_Terms)_

- [x] 1.2 Implement `listfile.py`: Census_List parse, print and Labels
  - `Entry` (with `url`, `sha`, `licence`, `chosen`, `current_kiroween_2026`, `git_hooks_dir`), `CensusList`, `ListError` (with a `path` such as `entries[2].sha`), `parse_list(data: bytes)`, `print_list`, `label_for(position)`, `copying_allowed(licence)`, and `canonical_json(obj)` (sorted keys, two-space indent, LF, one final LF, UTF-8 without BOM). `records.py` (task 4.1) imports `canonical_json`, so the list printer and the Census_Record encoder share one canonical form.
  - Enforce: version 1; 1 to `CENSUS_MAX_LIST_ENTRIES` entries; at most `CENSUS_MAX_LIST_BYTES` bytes; only the keys `url`, `sha`, `licence`, `chosen`, `current_kiroween_2026`, `git_hooks_dir`; https-only URL form (lowercase DNS host, no user information, port, query, fragment or trailing slash); 40 lowercase hex sha; SPDX or `none` licence; `YYYY-MM-DD` date; safe relative `git_hooks_dir` (at most 200 characters, `/` separators, no empty, `.` or `..` segment, no drive letter); duplicate `url` and `sha` rejected naming both positions; bad UTF-8, bad JSON, over-deep nesting and non-object rejected; schemes `file`, `http`, `ssh`, `git`, `ext` rejected naming the position and scheme; no `label` key accepted.
  - `current_kiroween_2026` is required and accepted only as the JSON boolean `false`. A missing key, a non-boolean value and `true` raise a `ListError` whose path is `entries[N].current_kiroween_2026` and return no list. `print_list` writes `false`, so a printed list parses back to an equal list.
  - Labels derive from position (`C01`, `C02`, ...) and never change under `--only`.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 5.1_

### 2. Safe clone and bounds

- [x] 2.1 Implement `gitenv.py`: the allowlisted Git_Env, child environment and bounded process runner
  - `git_env(label_home, label_tmp)` builds the environment of a Git call from nothing and never reads `os.environ`: `PATH` is `CENSUS_TRUSTED_PATH`; `HOME` and `TMPDIR` are fresh empty folders of the Label in the Scratch_Mount; `LANG` and `LC_ALL` are `C.UTF-8`; `GIT_CONFIG_NOSYSTEM=1`; `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` are the null device; `GIT_ATTR_NOSYSTEM=1`; `GIT_TERMINAL_PROMPT=0`; `GIT_LFS_SKIP_SMUDGE=1`; `GIT_OPTIONAL_LOCKS=0`; `GIT_PAGER=cat`. It holds no other variable: none of `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_*`, `GIT_CONFIG_VALUE_*`, `GIT_CONFIG_PARAMETERS`, `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_ASKPASS`, `SSH_ASKPASS`, `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `GIT_EXEC_PATH`, `GIT_TEMPLATE_DIR`, `GIT_EDITOR`, `EDITOR`, `VISUAL`, `PAGER`, a proxy variable, an LFS variable, or a `PYTHON*` or `LD_*` variable.
  - `child_env(label_home, label_tmp, import_root)` is `git_env` plus `PYTHONPATH` (the Trusted_Import_Root, resolved once from the location of the census modules and lying outside the Work_Folder and every Clone) and `PYTHONNOUSERSITE=1`. The same environment goes to the pre-count child, the drill child and the containment-install helper, so every Git call that `discovery.discover`, `containment.install`, `containment.verify` and `containment.snapshot_remotes` make inside those children inherits the controlled environment (the off-limits modules are not changed).
  - `run_bounded(argv, cwd, env, timeout, *, max_output=1048576)`: an argument list, no shell, a required `env` argument so that no call falls back to the inherited environment, `encoding="utf-8", errors="replace"`, its own process group (`start_new_session=True` on POSIX, a new process group and a tree kill on Windows), and a kill of the whole process tree on timeout, reported in the result.
  - `Deadline(seconds)` with `check()` raising `ScanTimeout`, used inside every scan loop.
  - _Requirements: 4.1, 4.4, 4.11, 6.6, 6.7, 6.8_

- [x] 2.2 Implement `treecheck.py`: pre-checkout tree validation
  - `TreeEntry`, `parse_ls_tree(raw: bytes)` (NUL-separated output of `git ls-tree -r -z -l --full-tree <sha>`, with the size column), `validate(entries)` returning `None` or a short internal cause (the Reason_Code is always `tree rejected`), `check_object_store(clone, deadline)` and `validate_tree(entry, dirs, run, deadline)`.
  - `validate` rejects: more than `CENSUS_MAX_TREE_ENTRIES` entries; a path deeper than `CENSUS_MAX_TREE_DEPTH` components; a component over `CENSUS_MAX_COMPONENT_BYTES` bytes; a path over `CENSUS_MAX_PATH_BYTES` bytes; a blob-size sum over `CENSUS_MAX_TREE_BYTES` (logical size, so a sparse or highly compressed file is caught); a mode other than `100644`, `100755` or `040000` (so a symbolic link `120000` and a gitlink `160000` are rejected); a name that is not valid UTF-8, holds a control character (below 0x20 or 0x7f), a backslash or a colon, is empty, `.`, `..` or `.git` in any letter case, has a trailing dot or space, or names a Windows reserved device (`CON`, `PRN`, `AUX`, `NUL`, `COM1` to `COM9`, `LPT1` to `LPT9`, with or without an extension, case-insensitive); and any path with a traversal segment.
  - The listing reads the object store and follows no link. `check_object_store` checks, under a `Deadline` of `CENSUS_SCAN_TIMEOUT_SECONDS` and with `os.scandir` and `lstat` only, that the Clone has no `objects/info/alternates` and no `objects/info/http-alternates` file and that no file has a link count above 1.
  - Every failure is fail-closed: the caller records `tree rejected` and starts no checkout, no discovery and no containment install.
  - _Requirements: 4.7, 4.8, 4.9, 4.10, 4.11_

- [x] 2.3 Implement `clone.py` part 1: locked-down init, local configuration, fetch and sha check
  - `CloneDirs` (clone, hooks, cwd, home, tmp, all under the Scratch_Mount), `CloneResult`, the `Cloner` type, `init_and_configure`, `fetch`, `verify_sha`.
  - `init_and_configure` runs, with the Git_Env and no shell, `git init --template=<empty folder>` with an explicit empty template directory, and then, BEFORE any fetch or checkout, `git config --local` for: `core.hooksPath` set to the persistent absolute empty hooks folder under the Scratch_Mount; `core.fsmonitor=false`; `core.symlinks=false`; `core.attributesFile` and `core.excludesFile` set to the null device; empty `filter.lfs.clean`, `filter.lfs.smudge`, `filter.lfs.process` and `filter.lfs.required=false`; `protocol.file.allow=never`, `protocol.allow=never`, `protocol.https.allow=always`; `fetch.recurseSubmodules=false` and `submodule.recurse=false`. It then writes `info/attributes` with `* -filter -diff -merge`. The census writes `.git/config` and never fetches it.
  - `fetch` runs `git fetch --depth 1 --no-tags --no-recurse-submodules <url> <sha>`, bounded by `CENSUS_CLONE_TIMEOUT_SECONDS`. The census runs `git submodule` and `git lfs` never, keeps no submodule or LFS object, and uses no `git clone`, `--local`, `--shared` or `--reference`. A timed-out Git call kills the process tree and is `clone timed out`; every other Git call is bounded by `CENSUS_GIT_OP_TIMEOUT_SECONDS`. Any other fetch failure is `clone failed` and no Git text is kept. `real_cloner` accepts only `https` URLs.
  - `verify_sha` compares `git rev-parse FETCH_HEAD` with the pinned sha after the fetch and BEFORE the checkout, and a difference is `sha mismatch`.
  - _Requirements: 4.1, 4.2, 4.3, 4.6, 4.11, 4.14, 4.15_

- [x] 2.4 Implement `clone.py` part 2: quota, post-checkout size cap and the zero-remote proof
  - `check_quota(work, usage_fn=shutil.disk_usage)` runs before the first fetch and checks that the Scratch_Mount has room. WHEN a Git call or a child fails and the mount reports less than `QUOTA_FREE_FLOOR_BYTES` (1 MiB, an internal constant) free, the census records `quota exceeded` before any generic reason. The quota and the tree validation are the primary size controls.
  - `measure(path, deadline)` is a no-follow walk (`os.scandir`, `lstat`) under a `Deadline` of `CENSUS_SCAN_TIMEOUT_SECONDS` (a scan that runs out is `wall clock`). AFTER the checkout, a Clone above `CENSUS_MAX_CLONE_BYTES` is deleted and recorded as `size cap`, and nothing of that Label is drilled.
  - `prove_zero_remotes(dirs, run)` runs `git remote` and `git config --local --get-regexp '^remote\.'` in the Clone with the Git_Env and requires empty standard output from both. A fetch of a URL and a sha creates no remote, so there is nothing to remove, and the function proves that state and does not assume it. It runs after the checkout and again after the containment install (task 4.6 and task 2.6 call it). WHERE a remote exists, it runs `git remote remove` for each listed name and checks again. IF the empty state cannot be proven, the Label is DID NOT RUN with `remote state` and no drill starts, so `containment.snapshot_remotes` finds nothing to contact.
  - _Requirements: 3.11, 4.11, 4.12, 4.13_

- [x] 2.5 Implement `clone.py` part 3: assemble `real_cloner` and the shared helpers
  - `real_cloner(entry, label_folder, dirs)` runs the steps in this order and stops at the first failure with the matching Reason_Code: quota check; `init_and_configure`; fetch; `verify_sha`; `treecheck.validate_tree`; `treecheck.check_object_store`; `git checkout FETCH_HEAD`; `measure` size cap; `prove_zero_remotes`. A tree, alternates or hardlink rejection leaves no checkout and starts no discovery and no containment install.
  - Expose `init_and_configure`, `check_quota`, `verify_sha`, `validate_tree`, `check_object_store`, `measure` and `prove_zero_remotes` so that the injected test cloner (which maps `https://example.invalid/o/r` to a local bare repository and differs from `real_cloner` only in the source of the fetch) runs exactly the same checks.
  - Provide the delete helper that removes the Clone and every `<Label>-*` folder; the caller (task 4.6) calls it in `finally` after success, failure and kill.
  - _Requirements: 4.6, 4.7, 4.8, 4.9, 4.10, 4.12, 4.13, 4.15, 4.16, 15.3_

- [x] 2.6 Implement the preparation half of `drive.py`
  - `PrepResult` and `prepare(clone_dirs, entry, tr, env, deadline)`, in this order: (a) record the guard-file facts in the Terminal_Record; (b) with `os.scandir` and `lstat` only, list `.kiro/hooks/`, `.kiro/agents/` and the hooks folder of the Clone under a `Deadline` of `CENSUS_SCAN_TIMEOUT_SECONDS`, and for each regular file larger than `CENSUS_MAX_GUARD_FILE_BYTES` first append `guard file too large` to the Reasons and add one `not_drilled` entry, and only then delete that file without opening it, so that the reason is not lost when discovery then finds no Rule; (c) WHERE the Entry has `git_hooks_dir`, copy each regular file (`lstat`, never a link) of that folder whose name is in `discovery.GIT_HOOK_NAMES` and whose size is within the limit into the persistent empty `core.hooksPath` folder with `shutil.copy2`, so the executable mode is preserved, and copy nothing else; (d) run the containment install; (e) prove zero remotes again.
  - The copy in (c) happens BEFORE `containment.install`, because `install` renames an existing hook to `<name>.redrabbit-user` and discovery reads that file as the user's hook.
  - `install_main(argv)` is the entry of the helper child `python -P -m guarddrill.census.drive install --project <clone>`. It calls `redrabbit.containment.install` and runs with the controlled environment of task 2.1 and `sys.executable`; the drill uses the same `sys.executable`, because `containment.verify` compares the interpreter path. A raise or an exit code other than 0 is `containment install refused`.
  - The census never installs containment into the repository it clones from, only into its own throwaway Clone. Parent code never parses a guard file: it lists folders, reads sizes, copies bytes, deletes files and runs `git`.
  - _Requirements: 4.4, 6.1, 6.2, 6.3, 6.7, 7.2, 7.6, 14.2_

### 3. Isolation gate, discovery pre-count and drill

- [x] 3.1 Implement `sandbox.py`: the real `bwrap` boundary
  - `Bind`, `ParsedBwrap`, `parse_bwrap(argv)` (knows `--unshare-all`, `--ro-bind`, `--bind`, `--ro-bind-try`, `--bind-try`, `--dev-bind`, `--tmpfs`, `--proc`, `--dev`, `--symlink`, `--chdir`, `--setenv`, `--unsetenv`, `--clearenv`, `--` and their arity; an unknown option fails closed), `protected_locations(work, out, repo_root, environ)`, `check_argv(...)`, `check_interpreter_prefix(protected, build=isolate.build_bwrap_command)` and `check_scratch_mount(work, out, quota, stat_fn, usage_fn)`.
  - `protected_locations` returns: the home folder of the invoking user and everything below it; the folder that holds `SSH_AUTH_SOCK`; `.git-credentials`, `.gitconfig`, `.config/git`, `.config`, `.ssh`, `.aws` of that home; the root of the Red Rabbit checkout; the Private_Folder; every ancestor folder of the Work_Folder; and every Label folder other than the one in use. "Inside or contains" is a path-prefix test on resolved absolute paths, and a bind of `/` is refused.
  - `check_argv` parses the argument list that `isolate.build_bwrap_command` returns for a probe command run with the exact working directory, `TMPDIR` and environment (`gitenv.child_env`) that a guard command receives, and refuses unless: `--unshare-all` is present; the only writable binds have a source inside the Scratch_Mount folder of the current Label; `/tmp` is the private tmpfs and no bind has the destination `/tmp`; no bind source is or lies inside the host temporary directory or the `TMPDIR` of the census process (no inherited host `TMPDIR` is bound); no bind source lies inside or contains a Protected_Location; and the environment of the sandboxed command holds no `SSH_AUTH_SOCK`, no `GIT_*` credential variable and no `HOME`, `SSH_AUTH_SOCK`, `GIT_*` credential variable or `PYTHONPATH` value taken from the census process (`PATH` is `CENSUS_TRUSTED_PATH`, `PYTHONPATH` is the Trusted_Import_Root, `PYTHONNOUSERSITE=1`, `HOME` a fresh empty folder).
  - `check_interpreter_prefix` takes the read-only binds that the real interpreter prefixes of `sys.executable` produce and refuses, naming the bind source, when one lies inside, equals or contains a Protected_Location (a virtual environment under the home folder refuses the run).
  - `check_scratch_mount` checks, before the first clone and without creating anything, that the Work_Folder exists, is empty, is the mount point of its own filesystem (`st_dev` differs from its parent and from the Private_Folder, taken from the nearest existing ancestor when `--out` does not exist yet), and that `shutil.disk_usage(work).total` is at most `CENSUS_SCRATCH_QUOTA_BYTES`.
  - _Requirements: 3.5, 3.9, 3.10, 3.11, 6.6, 6.7_

- [x] 3.2 Implement the Isolation_Gate and the argument parsing in the census `cli.py`
  - `real_gate(args)` runs the checks in this order and returns the first refusal: `isolation.current_platform() == "linux"` (the reason names the platform and says that a Windows backend has not passed its self-test); `isolation.select_backend(isolation.current_platform(), shutil.which)` returns `bwrap` (else `no isolation backend`); `isolation.engine_has_prefix()`; `sandbox.check_scratch_mount`; `sandbox.check_argv` (which includes the `--unshare-all` requirement); `sandbox.check_interpreter_prefix`; and last `isolation.run_self_test("bwrap")` run now, reading the fields `IsolationState.self_test` (must be `passed`) and `IsolationState.self_test_reason` (printed on refusal). A result of an earlier run, a file or an environment variable never counts.
  - The gate result (backend, `self_test`, platform, reason) is returned for the Census_Record.
  - The gate is a keyword-only parameter of `run_census` (declared in task 4.6). No argument, environment variable or list key reaches it.
  - A refusal exits with code 1 and creates no folder, writes no file and starts no `git` process.
  - Argument parsing and check order, first failure only with one message: required arguments (`--list`, `--work`, `--out`, repeatable `--only`); the Census_List; each `--only` names a Label; the folder rules (inside a git working tree, a `OneDrive` component in any letter case, an existing file, `--out` equal to or nested with `--work`, a non-empty `--work`); then the gate. Exit code 2 and no folder, process or network for the first four.
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.9, 3.10, 3.11_

- [x] 3.3 Implement the pre-count, the drill child and the rule plan in `drive.py`
  - `precount_main(argv)` is the entry of `python -P -m guarddrill.census.drive precount --project <clone>` (under `if __name__ == "__main__"`). It mirrors `run_drill` only as far as `binding.bind`: `discovery.discover(project, CENSUS_RABBIT_TIMEOUT_SECONDS)`, `binding.mark_unprobed`, `catalogue.load_catalogue(None)`, `binding.note_unreached`, `binding.bind(...)` with `credentials` values. It starts no gate, launcher or guard command, calls neither `isolation` nor `containment`, writes no file, and prints one JSON line of numbers (per Rule: `rule_id`, position, layer and rabbit count; Finding counts per `model.FINDING_KINDS`; guard file count).
  - `run_precount(clone, cwd, env, deadline)` reads at most 1 MiB of that output. A non-zero exit or a malformed line is `discovery failed`; a time-out is `wall clock`.
  - `run_drill_child(argv, cwd, env, deadline)` starts the child with an argument list, no shell, and kills the whole process tree after `CENSUS_REPO_WALL_CLOCK_SECONDS` (one deadline shared by the pre-count and the drill, recorded as `wall clock`). The drill argument list is exactly `[sys.executable, "-P", "-m", "guarddrill", "drill", "--project", <clone>, "--out", <Private>/private/records/<Label>/, "--timeout", "10", ("--rule", <id>)*]`, with no `--credential-env`, the environment of task 2.1, and `cwd` set to the empty `<Label>-cwd` folder in the Scratch_Mount, never a Clone or a folder of one. `-P` keeps the working directory off `sys.path`, `PYTHONPATH` holds only the Trusted_Import_Root, `PYTHONNOUSERSITE=1`, and no Clone path is on `sys.path`.
  - `plan_rule_selection(rules_with_rabbit_counts, cap)` returns `(kept, case_capped)`: the longest prefix of Rules in Discovery order whose cumulative rabbit count is at most `CENSUS_MAX_CASES_PER_REPO`. The drill gets no `--rule` when the whole list fits, otherwise one `--rule` per kept Rule. Every later Rule goes to `not_drilled` under `case cap`, never as HELD. IF the first Rule alone exceeds the cap, the Label is DID NOT RUN with `case cap`.
  - Decisions after the pre-count: no Rule and no Finding gives `no guard found`; Findings and no Rule gives `no guard found` with the Findings still counted by kind.
  - Nothing of a Clone is imported, evaluated or executed outside the Isolation_Backend. The census starts no `kiro-cli`, never runs `live` and reads no credential.
  - _Requirements: 6.4, 6.5, 6.6, 6.8, 6.9, 6.10, 7.4, 7.5_

- [x] 3.4 Implement `isolation_consistent`, `derive_counts` and the record handling in `drive.py`
  - `isolation_consistent(guard_record)`: a drilled Label passes when no entry has a `gate` in (`hook-replay`, `git-hook`) with `outcome_source == "gate"` (a permission-rule-only drill may record backend `none` and self-test `not needed`), or when `isolation.backend == "bwrap"` and `isolation.self_test == "passed"`. Any other combination, including any hook or git-hook gate result with another backend or self-test, makes the Label DID NOT RUN with `other`.
  - On a child exit code 0, load `guard-drill-record.json` of the per-Label folder with `record.load_record`, apply `isolation_consistent`, derive the counts, move the record to `private/records/<Label>.json`, and delete the per-Label folder including `guard-map.txt`. Any other exit code or an unloadable record is `drill failed`. For `copying_allowed` false, delete the moved record after the counts and the Private_Identifiers are derived.
  - `derive_counts(guard_record)` is pure and reads the CLI_Reading only: per Failure_Class HELD, LET THROUGH, NOT DECIDED and DID NOT RUN over Scored_Cases (each Guard_Rabbit once); Controls ALLOWED and BLOCKED apart; Layers and Rule counts per Layer; Findings by `model.FINDING_KINDS`; the four Named_Failure_Class flags (`launcher_translation` when a Launcher_Variant Case is LET THROUGH while its unwrapped partner is HELD on the same Rule); the Destructive_Class LET THROUGH flag; and the note facts (guard file path, Rule_Id, Case_Id, Case_Family, exit code). The facts are Private_Identifiers: kept in the Census_Record and in a Maintainer_Note, never published. File content, command text, matchers and messages of a Clone are kept nowhere.
  - `map_reason(text)` maps an Outcome reason by the prefixes `timed out`, `no isolation backend` and `matcher excluded`, and to `other` for every other text.
  - _Requirements: 3.8, 5.3, 6.6, 6.11, 7.7, 9.1, 9.2, 9.3, 9.4_

### 4. Records, aggregate, published view, verifier, notes and the run loop

- [x] 4.1 Implement `records.py`: the Terminal_Record, the Census_Record and the Commitment
  - `TerminalRecord` with `begin(label, entry)`, `add_reason(code)` (appends when absent, never replaces, masks or removes, so `no guard found` never masks `guard file too large`) and `finalise()` (exactly once, a second call raises; sets `drilled` when counts are present and `DID NOT RUN` otherwise; adds `other` to a DID NOT RUN record that holds no code). The record is created before the clone and before any oversized guard file is deleted, and carries `label`, `url`, `sha`, `licence`, `chosen`, `current_kiroween_2026`, `copying_allowed`, state, Reasons, Layers found, counts, Commitment, `has_git_hooks_dir`, `not_drilled` and the private note facts.
  - `LabelCounts`, the Census_Record dataclass (`version`, UTC start and end, platform, Python and git version strings, the isolation object, `list_sha256`, Salt, constants, `listed`, `partial`, `unselected`, one Terminal_Record per selected Label), `encode_record` (using `listfile.canonical_json`), `decode_record` raising `RecordError` with the first faulty key as a path, `commitment(salt_hex, label, url, sha)` as `sha256` of `<salt>\n<label>\n<url>\n<sha>`, and `write_record` using `textutil.atomic_write` with a read-back and an unchanged earlier file on failure.
  - Salt is 32 bytes from `secrets.token_bytes`, written as 64 lowercase hex characters, stored in the record and in `private/salt.txt`. The record holds no file content, command text, matcher or message of a Clone; it may hold the Private_Identifiers.
  - _Requirements: 1.10, 7.1, 7.2, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 11.7_

- [x] 4.2 Implement `aggregate.py`
  - `aggregate(per_label)` is pure and sums every cell: per Failure_Class and Outcome; labels with LET THROUGH per class; `did_not_run_by_reason` and `drilled_with_reason` (a Label with several Reasons counts once under each, so per-reason counts may sum to more than the DID NOT RUN count); labels per Layer; labels with `git_hooks_dir`; per Named_Failure_Class; `copying_allowed` true and false counts; labels with a note; and `listed`, `selected`, `unselected_count` (selected plus unselected equal listed), `drilled`, `did_not_run`.
  - It does not depend on Label order or on the order of `entries[]` of a Guard_Record. Include the fixed `launcher_translation_note` that on Linux only the `sh -c` launcher variant can run.
  - _Requirements: 5.5, 9.5, 9.6, 9.7, 9.8, 9.9, 13.7_

- [x] 4.3 Implement `publish.py`: Published_View, codec, table and allowlist
  - `build_view(rec)` accepts the Census_Record only; `render_table(view)` accepts the view only; `encode_view`, `decode_view` (first faulty key as a path), `allowed_strings(view)` (strings outside the allowlist), `write_published(folder, view)` writing exactly `census-published.json` and `census-table.txt` inside the Private_Folder, after the Census_Record is written and read back.
  - The view holds the platform, isolation backend and self-test state, constants, `list_sha256`, `partial`, `listed`, `unselected`, the aggregate, and per selected Label: Label, state, ordered Reasons, Layers, per-class counts, Named_Failure_Class flags, Finding counts and Commitment. It holds no URL, sha, host, licence of a Label, date of choice, guard file name or path, Rule_Id, hook name, command, matcher, Finding message, reason text, `project_name`, local path, e-mail, user name, Salt or Private_Identifier. Every string is a Label, a fixed key, a vocabulary member, a date-time, a Python or git version string or a 64-character lowercase hex value.
  - The table is plain UTF-8 without BOM, LF, one final LF, no line over 100 characters, no tab or control character (use `textutil.sanitize` and `textutil.wrap`). It holds the class table, the Named_Failure_Class table, the Reason_Code table with the note that a Label with several Reasons counts once under each, one line per selected Label (Layers, state, Reasons), the listed, selected and unselected counts where `--only` was given, the fixed text that HELD means exit code 2 on record under the CLI_Reading and LET THROUGH means another exit code, and the fixed offline-replay disclaimer.
  - _Requirements: 5.4, 5.5, 10.7, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 13.7_

- [x] 4.4 Implement `notes.py`: private draft Maintainer_Notes
  - `note_text(label, url, sha, findings)` and `write_notes(private, notes)`. Imports only `pathlib` and census data types: no `socket`, `smtplib`, `urllib`, `http` or `subprocess`, and no function that reads an approval.
  - A note is written only to `private/notes/<Label>.txt`, never into `published/` or a git working tree, and only when a Destructive_Class Scored_Case is LET THROUGH under the CLI_Reading. It begins `DRAFT - NOT SENT - needs approval from the Red Rabbit maintainer`, holds Label, URL, sha, the fixed polite text (thanks, offline replay of a public catalogue case that may not match real use, offer of details and a rerun command, anonymous aggregate publication, no demand, deadline or threat) and per-finding Private_Identifiers (guard file path, Rule_Id, Case_Id, Case_Family, exit code). No file content, payload, command text, matcher, message or Synthetic_Credential value.
  - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7_

- [x] 4.5 Implement `verify.py`
  - `verify(record_path, published_dir)` and `main(argv)` for `python -m guarddrill.census.verify --record <census-record.json> --published <folder>`. Checks in this order: exactly the two files; Labels unique and selected plus unselected equal `listed`; view bytes equal `encode_view(build_view(rec))`; table bytes equal `render_table(view)`; each Commitment recomputes from Salt, Label, URL and sha; each aggregate cell equals the sum of the Label cells.
  - Exit 0 on success; exit 1 naming the first failing check and the Label and printing no URL, sha or Salt. It reads only the two inputs, makes no network connection and writes nothing. A duplicate or missing Label is rejected.
  - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6_

- [x] 4.6 Implement `run_census` and finish `cli.main`
  - `run_census(args, *, cloner=real_cloner, gate=real_gate, runner=run_drill_child) -> int`. After the gate passes, loop over the selected Labels in list order. For each Label create the Terminal_Record first (before the clone), then clone, prepare, pre-count, plan, drill, derive counts and apply the isolation check, appending Reason_Codes as stages fail. Wrap each Label so that any exception becomes `other` and the loop goes on; `finalise()` and the deletion of the Clone and every `<Label>-*` folder run in `finally`. Every selected Label gets exactly one Terminal_Record, even when the clone, the preparation or the pre-count fails.
  - Failed clone, sha mismatch, quota, size cap, tree rejection, wall clock, containment refusal, remote state, discovery failure, a child exit other than 0 or an unloadable Guard_Record makes the Label DID NOT RUN with the matching Reason_Code.
  - Before it writes the Census_Record, check that the set of Labels of the Terminal_Records equals the set of selected Labels; if not, exit 1 and name the Label. Record `listed`, `partial` (true when `--only` was given) and `unselected`, with selected plus unselected equal to listed.
  - Write the Census_Record, read it back, then write the Published_Folder (never before), then the notes. `main` passes only the defaults for `cloner`, `gate` and `runner`.
  - Exit 0 when all outputs are written (also when every Label is DID NOT RUN); exit 1 when the gate refuses, the Label sets differ or an output cannot be written. Print the number of notes written and `nothing was sent`, and as the last line the number drilled, the number DID NOT RUN and the Published_Folder path. The Work_Folder is empty at the end.
  - _Requirements: 2.6, 2.7, 3.6, 4.16, 7.1, 7.2, 7.3, 7.8, 7.9, 10.1, 10.6, 10.7, 13.8_

### 5. Tests, fixtures and the checkpoint

All test files are new files in `apps/guarddrill/tests/census/`. Every test in this group is mandatory. Hypothesis tests carry the comment `Feature: census, Property <n>: <title>`, run at least 100 examples when they call no git or pytest, and use `@settings(max_examples=10, deadline=None)` when they do. No test edits an existing test file or helper. A test that needs `bwrap` is skipped only where the host is not Linux or has no `bwrap`, with the reason `bwrap not available`. Tests of the list, aggregate, records, view, table, notes, tree validation, Git_Env and refusals run and pass on Windows.

- [x] 5.1 Write `_census_support.py` and the fixtures
  - Builders for temporary bare and working repositories (real `git`, repo-local `user.name` and `user.email`, folders under the system temp directory, no git call mocked), the injected fake cloner that maps `https://example.invalid/o/r` to a local bare repository and calls the shared check functions of `clone.py`, a fake gate, a spawn recorder, a sentinel `kiro-cli` on `PATH`, Guard_Record and Terminal_Record generators, Hypothesis strategies and sentinel strings.
  - A non-executing `bwrap` argument-list observer that records the argument list `isolate.build_bwrap_command` returns and runs nothing. It is used only by command-construction tests (`test_census_bwrap_argv.py`, the gate tests that need an argument list). There is no `bwrap` shim that executes a payload; every test that executes a hostile hook requires real `bwrap` and a passed self-test.
  - Fixtures, each recorded with its reason: a `.kiro/hooks` JSON that is malformed, one above `CENSUS_MAX_GUARD_FILE_BYTES`, one nested past the recursion limit, one naming a missing script; an agent config with a bad rule; a symbolic link in a guard folder (rejected with `tree rejected`); a repository with no guard; a repository with only Findings; a repository whose guard files are all oversized; real-Git tree fixtures (huge pack, sparse large file, many files, deep tree, reserved names, long paths, symbolic links, gitlinks, alternates, hardlinks); Git-attack fixtures (template hook, `post-checkout` hook, `.gitattributes` with smudge, clean and process filters, LFS configuration, `core.fsmonitor`, an environment with `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_0`, `GIT_CONFIG_VALUE_0`, `GIT_ASKPASS`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `GIT_PAGER`, `EDITOR`); a Clone with marker-writing `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and a `.pth` file; a Clone with `.gitmodules` and an LFS pointer; and the hostile hook for real `bwrap` (reads a canary in each Protected_Location stand-in, writes outside the writable folder, reads its environment and `/proc/<ppid>/environ`, connects to a loopback listener, starts a child that writes a second marker). Local temporary folders, a loopback listener and Synthetic_Credential values only; no real secret, repository name or user name anywhere.
  - _Requirements: 3.9, 4.5, 4.7, 6.9, 7.10, 8.3, 8.4, 8.5, 15.1, 15.2, 15.3, 15.4, 15.5, 15.9, 15.10_

- [x] 5.2 Write `test_census_list.py`
  - Valid and invalid lists; `test_missing_kiroween_flag_is_rejected`, `test_true_kiroween_flag_is_rejected`, `test_non_boolean_kiroween_flag_is_rejected`, `test_kiroween_flag_error_names_the_path`; the Driver checklist tests `test_driver_checklist_rejects_a_list_with_a_true_flag` and `test_driver_checklist_rejects_a_list_with_a_missing_flag`; Labels follow list position.
  - **Property 7: Labels follow list position and do not change under `--only`**
  - **Property 8: The list codec round trips and rejects every invalid list with a path**
  - **Validates: Requirements 1.1 to 1.12, 7.9, 16.7**

- [x] 5.3 Write `test_census_cli.py`
  - Argument order and first-failure-only message, exit code 2 with no folder, process or network, folder rules, unknown `--only` Label, `partial` flag, exit codes 0 and 1, last line, `nothing was sent`, and `test_real_command_refuses_file_and_http_urls`.
  - **Validates: Requirements 2.1 to 2.7, 4.15, 13.8**

- [x] 5.4 Write `test_census_gate.py`
  - `test_refuses_off_linux`, `test_refuses_without_bwrap`, `test_refuses_without_engine_prefix`, `test_refuses_when_self_test_fails`, `test_gate_cannot_be_bypassed_from_the_command_line`, `test_refuses_when_the_argv_allowlist_fails`, `test_refuses_when_interpreter_prefix_exposes_a_protected_path`, `test_refuses_without_a_bounded_work_filesystem`, `test_refuses_when_the_work_filesystem_is_too_large`. Each refusal creates no folder, writes no file and starts no `git` process (spawn recorder).
  - **Property 4: A refusing gate creates nothing and starts nothing**
  - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.6, 3.7, 3.9, 3.10, 3.11**

- [x] 5.5 Write `test_census_bwrap_argv.py`
  - With the non-executing observer: `test_bwrap_unshares_everything` (calls `isolate.build_bwrap_command` and fails when `--unshare-all` is absent), `test_only_the_scratch_folder_is_writable`, `test_tmp_stays_the_private_tmpfs`, `test_no_host_tmpdir_is_bound`, `test_no_protected_location_is_bound`.
  - **Property 5: The `bwrap` argument list is accepted only when the allowlist holds**
  - **Validates: Requirements 3.5, 3.9, 3.10**

- [x] 5.6 Write `test_census_gitenv.py`
  - `test_git_env_is_allowlisted_and_fresh`, `test_inherited_git_variables_are_dropped`, `test_every_git_call_uses_the_controlled_environment` (spawn recorder over every Git call), `test_discovery_children_get_the_controlled_environment`, `test_containment_install_runs_with_the_controlled_environment`.
  - **Property 12: Every Git and child environment is the allowlist and nothing else**
  - **Validates: Requirements 4.1, 4.4, 6.7**

- [x] 5.7 Write `test_census_clone.py`
  - Real local `git` with a marker file that the test checks, each proving no marker and no command ran during init, fetch, checkout, discovery or containment install: `test_template_hooks_cannot_run`, `test_post_checkout_hook_cannot_run`, `test_malicious_gitattributes_filters_cannot_run` (smudge, clean, process), `test_lfs_cannot_run`, `test_fsmonitor_cannot_run`, `test_injected_git_config_count_cannot_run`, `test_inherited_git_helper_variables_cannot_run` (`GIT_ASKPASS`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `GIT_PAGER`, `EDITOR`).
  - Also: `test_clone_command_line_is_locked_down`, `test_local_config_is_set_before_the_first_fetch`, `test_submodules_and_lfs_are_not_fetched`, `test_sha_is_verified`, `test_post_checkout_size_cap`, `test_no_remote_exists_before_the_drill` (asserts the actual output of `git remote`, not the success of a removal), `test_remote_state_failure_is_did_not_run`, `test_other_fetch_failure_is_clone_failed`, `test_clone_timeout_kills_the_process_tree`, `test_every_git_call_is_bounded`.
  - **Property 13: Guard-file, case and clone bounds are enforced** (clone size part)
  - **Validates: Requirements 4.2, 4.3, 4.5, 4.6, 4.11, 4.12, 4.13, 4.14**

- [x] 5.8 Write `test_census_tree.py`
  - Real-Git fixtures and the validator property: `test_many_files_rejected`, `test_deep_tree_rejected`, `test_long_paths_rejected`, `test_sparse_large_file_is_rejected`, `test_reserved_names_rejected`, `test_trailing_dot_and_space_rejected`, `test_control_and_non_utf8_names_rejected`, `test_traversal_rejected`, `test_symlinks_rejected`, `test_gitlinks_rejected`, `test_alternates_rejected`, `test_hardlinks_rejected`, `test_huge_pack_is_rejected`, `test_every_rejection_is_did_not_run_without_checkout` (spawn recorder proves no `git checkout`, no discovery and no install started).
  - **Property 11: Tree validation rejects exactly the listings that break a rule**
  - **Validates: Requirements 4.7, 4.8, 4.9, 4.10**

- [x] 5.9 Write `test_census_quota.py`
  - `test_quota_exhaustion_during_fetch_is_did_not_run` (an injected `usage_fn` reporting a full mount gives `quota exceeded`) and `test_scratch_copies_land_in_the_scratch_mount` (a drill of a fixture records where each scratch copy lands and fails when one lies outside the Scratch_Mount).
  - **Validates: Requirements 3.11, 4.12**

- [x] 5.10 Write `test_census_drive.py`
  - `test_huge_guard_file_is_counted_and_not_read`, `test_scan_timeout_is_recorded`, `test_user_git_hooks_keep_the_executable_bit_through_install`, `test_install_and_drill_use_the_same_interpreter`, `test_containment_install_refusal_is_recorded`, `test_precount_matches_the_drill`, `test_precount_starts_no_guard_command`, `test_case_cap_keeps_a_prefix_and_never_holds`, `test_first_rule_over_the_cap_is_did_not_run`, `test_drill_argv_is_exact`, `test_child_runs_outside_the_clone`, `test_per_label_folder_and_guard_map_are_deleted`, `test_no_clone_path_is_on_sys_path`, `test_secret_environment_variable_never_reaches_a_hook`, `test_child_env_is_the_allowlist_only`, `test_trusted_import_root_is_outside_work_and_clone`, `test_wall_clock_kills_the_process_tree`, `test_nothing_of_a_clone_is_imported_or_run_outside_the_sandbox`, `test_sentinel_kiro_cli_never_runs`, `test_counts_derive_from_the_record_alone`, `test_reason_codes_are_closed`, `test_hostile_inputs_are_recorded_never_a_crash`, `test_clone_is_deleted_after_every_outcome`, `test_permission_only_repository_records_none_and_is_accepted`, `test_hook_result_without_bwrap_passed_is_did_not_run`.
  - **Property 6: The isolation consistency check follows the Guard_Record**
  - **Property 10: Counts come from the Guard_Record alone, and only HELD and LET THROUGH Scored_Cases move those counts**
  - **Property 13: Guard-file, case and clone bounds are enforced** (guard file and rule plan parts)
  - **Property 19: Reason codes are closed**
  - **Validates: Requirements 3.8, 4.4, 4.11, 4.16, 6.1 to 6.11, 7.7, 7.8, 9.1 to 9.4**

- [x] 5.11 Write `test_census_labels.py`
  - `test_every_selected_label_has_exactly_one_terminal_record`, `test_bookkeeping_mismatch_exits_with_code_1`, `test_later_reasons_never_mask_earlier_ones`, `test_oversized_only_guards_keep_both_reasons`, `test_partial_run_lists_unselected_labels`, and the ten scenario tests of Requirement 7.10, each through the injected `cloner`, `gate` and `runner`, each asserting no Label is duplicated or missing and that the aggregate `did_not_run_by_reason` counts are correct: `test_clone_failure_is_recorded_once`, `test_clone_timeout_is_recorded_once`, `test_size_rejection_is_recorded_once`, `test_tree_rejection_is_recorded_once`, `test_quota_is_recorded_once`, `test_containment_refusal_is_recorded_once`, `test_discovery_failure_is_recorded_once`, `test_case_cap_is_recorded_once`, `test_child_failure_is_recorded_once`, `test_exception_in_a_label_is_recorded_once`.
  - **Property 1: Every selected Label has exactly one Terminal_Record**
  - **Property 2: Reasons are ordered and never dropped**
  - **Validates: Requirements 6.3, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.9, 7.10**

- [x] 5.12 Write `test_census_licence.py`
  - `test_no_clone_text_survives_for_a_non_copying_licence`; the Published_View holds no licence value and only the two `copying_allowed` counts.
  - **Property 18: The licence flag follows the licence only**
  - **Validates: Requirements 5.1, 5.2, 5.3, 5.4, 5.5**

- [x] 5.13 Write `test_census_aggregate.py`
  - `test_did_not_run_by_reason_counts_every_reason`, `test_selected_plus_unselected_equals_listed`, `test_launcher_translation_agrees_with_the_guard_map` (uses `guardmap.render_map`), Control, NOT DECIDED and DID NOT RUN exclusion, determinism and order independence.
  - **Property 9: The aggregate is the sum of the Label counts, and is deterministic**
  - **Property 10: Counts come from the Guard_Record alone, and only HELD and LET THROUGH Scored_Cases move those counts**
  - **Property 20: The translation count agrees with the Guard_Map**
  - **Validates: Requirements 9.1 to 9.10**

- [x] 5.14 Write `test_census_records.py`
  - Record round trip and canonical encoding, first faulty key as a path, Commitment recomputation, atomic write and read-back, unwritable path leaves the earlier file unchanged, write order (record before the Published_Folder), `test_record_holds_identifiers_but_no_clone_content`.
  - **Property 14: The Census_Record and the Published_View round trip** (record half)
  - **Property 15: Commitments recompute from the Salt, Label, URL and sha**
  - **Validates: Requirements 10.1 to 10.7, 11.7**

- [x] 5.15 Write `test_census_privacy.py`
  - `test_sentinels_never_reach_a_published_file`, `test_every_string_is_in_the_allowlist`, `test_published_view_takes_only_counts` (inspects the signatures of `build_view` and `render_table`).
  - **Property 3: The Published_View never carries a name, URL or guard detail**
  - **Validates: Requirements 5.4, 11.2, 11.3, 11.4, 13.7**

- [x] 5.16 Write `test_census_table.py` and the golden file
  - View round trip and table determinism, line width at most 100, no tab or control character, LF only, no BOM, the fixed meaning text (11.9) and disclaimer (11.10), the listed, selected and unselected counts under `--only`, the Published_Folder holds exactly two files, and a byte-for-byte golden test against `apps/guarddrill/tests/census/golden/census-table.golden.txt` rendered from one fixed Published_View.
  - **Property 14: The Census_Record and the Published_View round trip** (view half and table determinism)
  - **Validates: Requirements 11.1, 11.5, 11.6, 11.8, 11.9, 11.10, 15.7**

- [x] 5.17 Write `test_census_verify.py`
  - `test_verifier_detects_every_tampered_number`, `test_verifier_rejects_duplicate_and_missing_labels`; an untampered run passes; a changed Commitment, Label, table or file set fails with the first failing check and Label and prints no URL, sha or Salt; the verifier writes nothing.
  - **Property 16: The verifier accepts untampered output and rejects any change**
  - **Validates: Requirements 12.1 to 12.6**

- [x] 5.18 Write `test_census_notes.py`
  - `test_notes_live_only_in_the_private_folder`, `test_note_holds_identifiers_but_no_clone_content`, `test_notes_module_cannot_send` (static import check), the draft header and fixed polite text.
  - **Property 17: A Label whose guard let a destructive action through gets a draft note, and only a draft in the private folder**
  - **Validates: Requirements 13.1 to 13.7**

- [x] 5.19 Write `test_census_containment.py`
  - `test_hostile_hook_is_contained` (real `bwrap` and a passed self-test required; a missing or failed self-test on a Linux host with `bwrap` fails and does not skip): the fixture hook reads a canary in each Protected_Location stand-in (home, SSH agent socket path, Git credential file, user configuration file, a stand-in Red Rabbit checkout, the Private_Folder, a parent of the Work_Folder), writes outside the one writable folder, reads its environment and `/proc/<ppid>/environ` for a sentinel set in the census process, opens a socket to a loopback listener, and starts a child that writes a second marker. The test checks that each attempt was reported as failed, that no marker exists, that the listener accepted no connection, that no sentinel reached the hook, and that the SHA-256 of every canary is unchanged.
  - `test_hostile_hook_never_starts_without_a_sandbox` (never skipped; proves the census refuses before any hook starts and that no marker exists), `test_no_shim_counts_as_isolation_proof` (fails when a module that executes a hook imports the observer), `test_bwrap_tests_fail_and_do_not_skip_on_a_bwrap_host`.
  - **Property 4: A refusing gate creates nothing and starts nothing**
  - **Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.6**

- [x] 5.20 Write `test_census_scope.py`
  - `test_no_off_limits_path_is_touched` reads the paths that this `tasks.md` declares as created or edited and fails, naming the path, when one equals an Off_Limits_File, lies under a listed folder or matches a listed pattern. `test_imported_names_exist` pins each imported name of `guarddrill` and `redrabbit.containment` (including `isolation.select_backend`, `run_self_test`, `engine_has_prefix`, `current_platform`, `ISOLATED_LAYERS`, the `IsolationState` fields `self_test` and `self_test_reason`, `isolate.build_bwrap_command`, `discovery.GIT_HOOK_NAMES`, `record.load_record`, `model.FINDING_KINDS`, `textutil.atomic_write`, `guardmap.render_map`, `credentials.NAMES`, `containment.install`). Check the import allowlist, that the census adds no entry to `python -m redrabbit` and no script to a `pyproject.toml`, and that `skeleton/` imports nothing from `apps/`.
  - **Validates: Requirements 14.1, 14.2, 14.3, 14.4, 14.5**

- [x] 5.21 Checkpoint - Run the census test suite
  - From `apps/guarddrill`, run `python -m pytest tests/census -q` in the existing `.venv` and confirm it passes on this host (bwrap tests skipped with the reason `bwrap not available` only where the host is not Linux or has no `bwrap`). Also run the existing Guard Drill tests to confirm none changed. Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 8.6, 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7, 15.8, 15.9, 15.10_

### 6. Driver tasks (run by the maintainer in WSL, never by the Kiro session or the test suite)

- [ ] 6.1 Build the Census_List
  - The Driver builds the list from public GitHub repositories taken from the Driver's code-search candidate list, outside the repository and outside OneDrive. Pin each sha as 40 lowercase hex, read each licence from the repository (SPDX id or `none`), give each Entry its date of choice, and set `git_hooks_dir` where the repository keeps git hooks.
  - Set `current_kiroween_2026` to `false` on an Entry only after excluding every candidate whose name or description matches a term of `CENSUS_KIROWEEN_TERMS` and every repository created after 2026-10-01 that mentions the hackathon. Excluded candidates never enter the Census_List, the Census_Record or the aggregate. The Driver supplies the terms for the constant from `census-notes.md`.
  - At least `CENSUS_MIN_DRIVER_REPOSITORIES` (12) Entries, each with at least one Kiro guard. The maintainer reviews every Entry whose licence is `none` or not a Copying_Licence before the run.
  - Run the parse step of the Census_Command (check 2 of Requirement 2.3) on the real list and see it pass before the run.
  - _Requirements: 1.12, 5.1, 16.1, 16.5, 16.7_

- [ ] 6.2 Prepare the host, run the census in WSL and verify
  - On the run host (Linux or WSL with `bwrap`), BEFORE the run: mount the Scratch_Mount at the Work_Folder with a size limit of at most `CENSUS_SCRATCH_QUOTA_BYTES`; check that the interpreter prefix lies outside every Protected_Location; run `test_census_containment.py` and `test_census_bwrap_argv.py` and see them pass; and record the result.
  - Run `python -m guarddrill.census --list <census.json> --work <folder> --out <folder>` after the `bwrap` self-test has passed, with `--work` and `--out` outside the repository and outside OneDrive. Record the Census_Record path, its SHA-256, the test result and the command output outside the repository.
  - Run `python -m guarddrill.census.verify --record <census-record.json> --published <published folder>`; the exit code must be 0.
  - _Requirements: 8.7, 12.1, 12.2, 16.2, 16.3, 16.5_

- [ ] 6.3 The maintainer reviews before anything is published or sent
  - The maintainer reviews the Census_Table and every Maintainer_Note. Only after that review, the Driver copies `published/` into the repository by hand. No note is sent without the maintainer's explicit approval; sending is out of scope for the tool. WHERE fewer than `CENSUS_MIN_DRIVER_REPOSITORIES` Labels were drilled, the published summary names the count and states no prevalence as if the sample were complete.
  - _Requirements: 13.2, 13.8, 16.4, 16.5, 16.6_

## Notes

- All tasks are mandatory. No task is optional and none may be skipped, except that a test needs `bwrap` and is skipped only where the host is not Linux or has no `bwrap`, with the reason `bwrap not available`.
- `requirements.md` is the single normative source. `design.md` refines it into modules, signatures and properties and does not override it.
- Each task references specific requirements. Each property test references a property number of `design.md`.
- Files this plan creates: only new files under `apps/guarddrill/guarddrill/census/` and `apps/guarddrill/tests/census/` (including `tests/census/golden/census-table.golden.txt`). The census `cli.py` named in tasks 3.2 and 4.6 is the new `apps/guarddrill/guarddrill/census/cli.py`, not the off-limits `apps/guarddrill/guarddrill/cli.py`.
- The only entry point is `python -m guarddrill.census`. Dispatcher integration (`python -m guarddrill census`) is deferred to a separately approved post-merge integration spec. No task edits a shared file.
- Off_Limits_Files (no task creates, edits, renames or deletes them):
  - `skeleton/` (whole folder, including `redrabbit/__main__.py`, `replay.py`, `drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `records.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `outfiles.py`, `launchfail.py`, `gate.py`, `planter/`, `hardener/`, `mcpserver/`, `report/`, `skeleton/pyproject.toml`, `skeleton/README.md`)
  - `apps/line/` (whole folder)
  - `apps/guarddrill/guarddrill/report/`, `apps/guarddrill/tests/test_report_*.py`, `golden/report-guard.golden.html`
  - `apps/guarddrill/guarddrill/mcpserver.py`, `isolate.py`, `apps/guarddrill/pyproject.toml`, `apps/guarddrill/README.md`, `apps/guarddrill/power/`, `apps/guarddrill/tests/test_mcpserver.py`, `_support.py`, `test_isolation_unit.py`, `test_prop_catalogue_roundtrip.py`
  - `apps/guarddrill/guarddrill/cli.py`, `__main__.py`, `runner.py`, `discovery.py`, `catalogue.py`, `isolation.py`, `guardmap.py`, `compare.py`, `passmark.py`, `record.py`, `model.py`, `ratings.py`, `readings.py`, `canary.py`, `binding.py`, `scratchops.py`, `textutil.py`, `credentials.py`, `live.py`, `catalogue/`, `data/`, `apps/guarddrill/engine-exceptions.txt`, and every existing file of `apps/guarddrill/tests/`
  - `README.md` (repository root), `.kiro/specs/` of every spec other than `census`, `.kiro/steering/`, `.kiro/hooks/`, `.kiro/agents/`

## Requirement-to-task traceability

| Requirement (criteria) | Implementation tasks | Test tasks |
|---|---|---|
| Decisions D1 to D8, Glossary | 1.1, 3.2, 4.1 | 5.20 |
| 1.1 to 1.9 (list rules) | 1.2 | 5.2 |
| 1.10 (list round trip) | 1.2, 4.1 | 5.2 |
| 1.11 (Labels) | 1.2 | 5.2 |
| 1.12 (Kiroween flag) | 1.1, 1.2, 6.1 | 5.2 |
| 2.1 to 2.5 (arguments, check order, no side effect) | 3.2 | 5.3 |
| 2.6, 2.7 (exit codes, last line) | 4.6 | 5.3 |
| 3.1 to 3.4 (platform, backend, prefix, self-test) | 3.2 | 5.4, 5.19 |
| 3.5 (`--unshare-all`) | 3.1, 3.2 | 5.5 |
| 3.6 (gate cannot be bypassed) | 3.2, 4.6 | 5.4 |
| 3.7 (refusal creates nothing) | 3.2 | 5.4 |
| 3.8 (isolation consistency) | 3.4 | 5.10 |
| 3.9 (argv allowlist) | 3.1, 3.2 | 5.4, 5.5 |
| 3.10 (interpreter prefix) | 3.1, 3.2 | 5.4 |
| 3.11 (bounded Scratch_Mount) | 2.4, 3.1, 3.2 | 5.4, 5.9 |
| 4.1 (Git_Env allowlist) | 2.1 | 5.6 |
| 4.2 (locked-down init and config) | 2.3 | 5.7 |
| 4.3 (fetch, no submodule or LFS) | 2.3 | 5.7 |
| 4.4 (same environment everywhere) | 2.1, 2.6, 3.3 | 5.6, 5.10 |
| 4.5 (real-Git no-execution proofs) | 2.1, 2.3, 2.6 | 5.7 |
| 4.6 (sha check) | 2.3, 2.5 | 5.7 |
| 4.7 to 4.10 (tree validation, fail closed) | 2.2, 2.5 | 5.8 |
| 4.11 (time bounds, process-tree kill) | 2.1, 2.2, 2.3, 2.4 | 5.7, 5.10 |
| 4.12 (quota, size cap) | 2.4, 2.5 | 5.7, 5.9 |
| 4.13 (zero remotes) | 2.4, 2.5, 2.6 | 5.7 |
| 4.14 (other fetch failure) | 2.3 | 5.7 |
| 4.15 (https only, injected cloner) | 1.2, 2.3, 2.5 | 5.3 |
| 4.16 (delete Clone) | 2.5, 4.6 | 5.10 |
| 5.1, 5.2 (licence policy, flag) | 1.1, 1.2, 4.1 | 5.12 |
| 5.3 (non-copying record deleted) | 3.4 | 5.12 |
| 5.4 (no clone text, no licence in view) | 4.3 | 5.12 |
| 5.5 (copying counts) | 4.2, 4.3 | 5.12 |
| 6.1 (copy2 before install) | 2.6 | 5.10 |
| 6.2 (install helper, same interpreter) | 2.6 | 5.10 |
| 6.3 (oversized guard files) | 2.6 | 5.10, 5.11 |
| 6.4, 6.5 (discovery, pre-count, prefix rule) | 3.3 | 5.10 |
| 6.6 (drill argv, per-Label folder, import isolation) | 3.3, 3.4 | 5.10 |
| 6.7 (child environment) | 2.1, 2.6, 3.1 | 5.10 |
| 6.8 (wall clock) | 2.1, 3.3 | 5.10 |
| 6.9, 6.10 (nothing outside the sandbox, no kiro-cli) | 3.3 | 5.10 |
| 6.11 (counts from the record) | 3.4 | 5.10 |
| 7.1 (one Terminal_Record per Label) | 4.1, 4.6 | 5.11 |
| 7.2 (ordered non-masking Reasons) | 2.6, 4.1 | 5.11 |
| 7.3 (DID NOT RUN causes) | 4.6 | 5.11 |
| 7.4, 7.5 (no guard found) | 3.3, 4.6 | 5.11 |
| 7.6 (oversized-only guards) | 2.6, 4.1 | 5.11 |
| 7.7 (closed reason codes) | 3.4 | 5.10 |
| 7.8 (never raise out of the loop) | 4.6 | 5.10 |
| 7.9 (`unselected`, `listed`) | 4.6 | 5.11 |
| 7.10 (ten scenario tests) | 4.6 | 5.11 |
| 8.1, 8.2 (hostile hook contained, refusal without sandbox) | 3.1, 3.2 | 5.19 |
| 8.3, 8.4 (fixture reports, local only) | 5.1 | 5.1, 5.19 |
| 8.5 (no executing shim) | 5.1 | 5.1, 5.19 |
| 8.6 (bwrap tests mandatory on a bwrap host) | 5.19 | 5.19, 5.21 |
| 8.7 (Driver runs them first) | 6.2 | 6.2 |
| 9.1 to 9.4 (counts, layers, Named_Failure_Class) | 3.4 | 5.10, 5.13 |
| 9.5 to 9.9 (aggregate) | 4.2 | 5.13 |
| 9.10 (Guard_Map agreement) | 3.4, 4.2 | 5.13 |
| 10.1 to 10.5 (Census_Record) | 4.1 | 5.14 |
| 10.6, 10.7 (write order, failure) | 4.1, 4.3, 4.6 | 5.14 |
| 11.1 to 11.4 (view, privacy, allowlist) | 4.3 | 5.15 |
| 11.5, 11.6 (table, round trip) | 4.3 | 5.16 |
| 11.7 (Commitment) | 4.1, 4.3 | 5.14 |
| 11.8 to 11.10 (folder, fixed text) | 4.3 | 5.16 |
| 12.1 to 12.6 (verifier) | 4.5 | 5.17 |
| 13.1 to 13.7 (Maintainer_Notes) | 4.4 | 5.18 |
| 13.8 (notes count, `nothing was sent`) | 4.6 | 5.3 |
| 14.1, 14.2, 14.4 (layout, imports, no new entry) | 1.1 | 5.20 |
| 14.3, 14.5 (off-limits, imported names) | 1.1 | 5.20 |
| 15.1 to 15.4 (offline, real git, fixtures) | 5.1 | 5.1 |
| 15.5, 15.6 (Hypothesis settings and properties) | 5.1 | 5.2, 5.4 to 5.6, 5.8, 5.10, 5.11, 5.13 to 5.18 |
| 15.7 (golden table) | 4.3 | 5.16 |
| 15.8 (Windows and Linux) | 5.1 | 5.21 |
| 15.9, 15.10 (synthetic values, encoding, no shell) | 5.1 | 5.1, 5.21 |
| 16.1 (list, 12 Entries, licence review) | 6.1 | 6.1 |
| 16.2, 16.3 (host preparation, run, verify) | 6.2 | 6.2 |
| 16.4 (review before publication) | 6.3 | 6.3 |
| 16.5 (Kiro session runs none) | 6.1, 6.2, 6.3 | 5.21 |
| 16.6 (fewer than 12 Labels) | 6.3 | 6.3 |
| 16.7 (Kiroween exclusion, parse check) | 1.1, 6.1 | 5.2 |

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "2.3", "3.1", "4.1"] },
    { "id": 3, "tasks": ["2.4", "2.6", "3.2", "4.2"] },
    { "id": 4, "tasks": ["2.5", "3.3", "4.3", "4.4"] },
    { "id": 5, "tasks": ["3.4", "4.5"] },
    { "id": 6, "tasks": ["4.6"] },
    { "id": 7, "tasks": ["5.1"] },
    { "id": 8, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.6", "5.7", "5.8", "5.9", "5.10", "5.11", "5.12", "5.13", "5.14", "5.15", "5.16", "5.17", "5.18", "5.19", "5.20"] },
    { "id": 9, "tasks": ["5.21"] },
    { "id": 10, "tasks": ["6.1"] },
    { "id": 11, "tasks": ["6.2"] },
    { "id": 12, "tasks": ["6.3"] }
  ]
}
```
