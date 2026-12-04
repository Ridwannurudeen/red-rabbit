# Requirements: Graveyard Shift

Graveyard Shift is a Kiro Crew app. Every night it runs a Red Rabbit drill on one configured repository. It posts a short report that says which planted bugs the tests caught and which got through, and which gates stopped catching a bug they caught the night before.

## Glossary

- **Drill**: one run of `python -m redrabbit drill`. It plants known bugs ("rabbits") in throwaway worktrees and records what each gate said.
- **Gate**: one check a rabbit is sent through. The allowed gates are `examples`, `full` and `reviewer`.
- **Credit gate**: a gate that starts kiro-cli and spends Kiro credits. Only `reviewer` is one.
- **Record**: the `drill-record.json` file a drill writes.
- **Night**: one run of the app, stored in its own folder under the output folder.
- **Fell asleep**: a gate that caught a rabbit on the previous night and did not catch the same rabbit tonight.
- **Output folder**: the one folder the app writes to (`out_dir` in the config).

## Requirements

### R1. Manifest

1. The `app.json` file SHALL contain only fields documented in the Kiro Crew App Kit manifest reference as read for this project: `name`, `version`, `displayName`, `description`, `agents`, `skills`, `mcpServers`, `crons`, `ui` and `permissions`.
2. The manifest SHALL have a kebab-case `name`, a semver `version`, and a non-empty `displayName` and `description`.
3. Every path the manifest lists (agent file, skill folder, UI entry source) SHALL exist in the package, except the UI build output `ui/dist/index.mjs`, which the owner builds.
4. The manifest SHALL list exactly one agent, one skill and one cron.

### R2. Cron and approvals

1. The manifest SHALL set `permissions.cron` to `true` and define one cron with a nightly schedule.
2. The cron SHALL ask the agent to call the `run_nightly` tool and post the returned report.
3. The package SHALL NOT contain any approval bypass: no `approval_mode: auto`, no auto-approval setting and no `allowedTools` entry for `run_nightly`.
4. The agent SHALL list in `allowedTools` only read-only tools (`latest_report`, `list_nights`, `get_night`, `check_config`).
5. A standalone script entry (`python -m graveyard_shift nightly`) SHALL run the same job without a model, so an operating-system scheduler can run it with no Kiro requests.

### R3. Credits

1. WHEN the configured gates do not include `reviewer`, THE drill command line SHALL NOT contain `--confirm-credits`.
2. WHEN the configured gates include `reviewer`, THE drill command line SHALL contain `--confirm-credits` exactly once.
3. THE default gates SHALL be `examples` and `full`.
4. WHEN a night used the `reviewer` gate, THE report SHALL say that Kiro credits were used. Otherwise it SHALL say that none were used.
5. THE app SHALL NOT start kiro-cli itself and SHALL NOT pass `--kiro-cli` or `--reviewer-agent` to the drill.
6. No tool argument or message SHALL be able to change the gates. The gates come only from the config.

### R4. Configuration and validation

1. THE config SHALL accept only these keys: `repo`, `spec`, `rabbits`, `out_dir`, `gates`, `seeds`, `label`, `timeout_secs`, `keep_runs`, `python`. Any other key SHALL be rejected.
2. IF `repo`, `rabbits`, `out_dir` or `python` is not an absolute path, THEN THE config SHALL be rejected.
3. IF a path is a network path (UNC, device path, or a drive of remote type), THEN THE config SHALL be rejected. The check SHALL apply to the path as written and to the resolved path.
4. IF `repo` does not exist, is not a folder, or holds no `.git` entry, THEN THE config SHALL be rejected.
5. IF `spec` is absolute, contains `..`, starts with `-`, does not exist in the repository, or resolves outside the repository, THEN THE config SHALL be rejected.
6. IF `rabbits` does not exist or is not a folder, THEN THE config SHALL be rejected.
7. IF `gates` is empty, is not a list of strings, or holds a name outside the allowed list, THEN THE config SHALL be rejected.
8. IF `out_dir` is inside the repository, contains the repository, or is a filesystem root, THEN THE config SHALL be rejected.
9. IF a value holds a NUL or control character, or is longer than 1024 characters, THEN THE config SHALL be rejected.
10. IF `seeds`, `timeout_secs`, `keep_runs`, `label` or `python` is out of range or of the wrong type (a boolean is not an integer), THEN THE config SHALL be rejected.
11. WHEN the config is rejected, THE app SHALL NOT start a drill.
12. IF the config file is JSON nested too deeply, THEN THE config SHALL be rejected with a message that says so.

### R5. Containment

1. THE app SHALL run the drill only as `python -m redrabbit drill ...`, built as an argument list with no shell.
2. THE app SHALL write only inside the output folder. It SHALL NOT write to the drilled repository, the spec folder or the rabbits folder.
3. THE app SHALL pass a `--out` folder inside the output folder.
4. THE app SHALL delete only night folders it created (names of the form `YYYYMMDDTHHMMSSZ`), only inside `<out_dir>/nights`, only real folders whose real path is inside the output folder, and only to keep the newest `keep_runs`. It SHALL NOT follow or delete a link. The recursive delete SHALL act through a per-entry handle that is not followed when the entry is a link, so a subfolder swapped for a link during the delete is removed as a link and not followed.
5. WHILE a drill is running, a second drill SHALL NOT start. A lock file in the output folder enforces this, and a lock older than the timeout plus 300 seconds is stale.
6. IF the drill runs longer than `timeout_secs`, THEN THE app SHALL stop it and report a timeout.
7. Before any write, delete or read under the output folder, THE app SHALL check each entry from the output folder down to the target without following links, and SHALL refuse a symlink, a junction, a hard-linked file (more than one link) and a real path outside the output folder. `nights` and each night folder are included.
8. THE app SHALL write each file through a fresh staging file created exclusively (`O_CREAT|O_EXCL`) and checked like the destination.
9. THE drill SHALL get an output folder that already exists and has passed the check in 7.
10. BEFORE each drill, THE app SHALL run `python -m redrabbit containment install <repo>` once, with the night folder as working directory, closed stdin, no shell and a timeout of the smaller of `timeout_secs` and 300 seconds. The install writes outside the output folder in three places, and these are the only writes the app causes there (an exception to 2, because the drill refuses to start without them): Red Rabbit's hooks in the repository's hooks folder (`.git/hooks`, or the absolute folder `core.hooksPath` names), moving a user's existing hook of the same name aside; the live folder inside the repository's git common folder; and an integrity record, one JSON file per repository, in the `.redrabbit/githook-integrity` folder under the user's home folder. A failed or stuck install SHALL end the night as `containment_failed`, or `not_installed` when the interpreter reports `No module named redrabbit` or cannot be started, and the drill SHALL NOT start.
11. WHEN a night folder is deleted, THE app SHALL pin the checked `nights` folder, open the night by name through that pin, and leave it alone unless its identity equals the one the check recorded. Below the night, the deleter checks what the platform lets it check, and no more. On Windows it lists a folder's child names, opens each child by name relative to the held folder without following a reparse point, and requires only that the child's attributes and an identity can be read; it does not compare that identity with anything recorded earlier, so a child swapped after the listing is deleted as whatever it then is, and a reparse point is removed as a link without touching its target. On POSIX it takes `lstat` of each child by name relative to the held directory descriptor: a non-folder is unlinked by name with no further identity comparison, and a folder is opened with `O_NOFOLLOW` and must be the object `lstat` saw; on the way back up the walk reopens `..` and compares it with the parent saved on the way down, and compares the child's `lstat` with the descriptor it closed before removing the child. Only a deletion that succeeded SHALL be counted. The delete SHALL be iterative, so a night nested thousands of levels deep cannot overflow the call stack, and on POSIX SHALL hold a bounded number of directory descriptors whatever the depth.
12. THE delete SHALL NOT change the mode or attributes of a link or of a hard-linked file. On Windows a read-only single-link file MAY have its read-only attribute cleared through its own identity-checked handle, and a directory that reports it is not yet empty (error 145) SHALL be retried on the same handle for at most 50 waits of 10 ms for the whole tree.
13. WHEN pruning, THE app SHALL keep the newest `keep_runs` nights and also the newest night whose stored status is `ok`.
14. THE lock SHALL be taken with two attempts. A lock file whose age is strictly greater than `timeout_secs` plus 300 seconds is stale and is removed, and the attempt repeated once.

### R6. Report

1. THE report SHALL show, per gate, the counts caught, escaped and did not run, taken from the record only.
2. THE report SHALL list each escaped rabbit with its id, promise id, a short claim and the gates it got through.
3. THE report SHALL compare tonight's record with the previous valid record. A rabbit is compared only when its id and patch id are the same on both nights, a gate is compared only when it ran on both nights, and a rabbit's verdict is compared only when that gate ran for that rabbit on both nights.
4. WHEN a gate caught a rabbit last night and let it escape tonight, THE report SHALL list it as "fell asleep" and put that section before the totals.
5. WHEN a gate let a rabbit escape last night and catches it tonight, THE report SHALL list it as "woke up".
6. WHEN there is no previous valid record, THE report SHALL say it is the first night and SHALL NOT list any change.
7. WHEN the base commit differs from the previous night, THE report SHALL say the code changed between the nights.
8. THE report SHALL be built from an allowlist, not from a list of bad patterns. (a) The report data SHALL follow a closed schema: every field other than a claim is checked against a strict grammar or a fixed set of values (label, UTC night id, hex commit, short ids, gate names, verdicts, failure categories, counts, an optional whole-number duration), no field holds log text, and a field outside the schema or outside its grammar is an error. (b) A claim is the only free text. It SHALL be cut to 4,096 characters before anything else runs, SHALL keep printable ASCII only, and SHALL be split at every Unicode line break, SHALL be cut from the first credential cue to the end of its line, and a cue with no value after it on its line SHALL also drop the next line (a mark sentinel or square bracket inside a cue SHALL NOT hide it; a word with a non-ASCII letter or a backslash escape next to a colon or equals sign SHALL be a cue; the words `authorization`, `bearer`, `digest`, `cookie`, a secret key name, `BEGIN`, a URL with credentials, found after look-alike letters of other scripts and full-width letters are folded to Latin, with no look-ahead patterns). Each remaining word SHALL be kept only when it is a number, a Python builtin, a word of the vendored wordlist, or a tracked path or source name of the configured repository; anything else, including a run of ten or more characters that mixes letters and digits, becomes `[x]`, an absolute path, or a path that starts after any other character (`-/etc`, `server1:/home`), (one segment, rooted without a drive, or with a space in the user folder, all included) becomes `[path]`, an e-mail address `[email]`, and a run of two or more name words `[name]`. The user name, the home folder and every folder name of a worktree, repository or output path SHALL be denied even when they are ordinary words. (c) The finished `report.md`, `report.json` and every stored report that is read back SHALL pass a check that does not share the scrubber's code: printable ASCII only, no credential cue, no absolute path or e-mail address, every word on the allowlist, no private value, and data inside the closed schema. A report that fails SHALL have its claims withheld, and one that still fails SHALL be replaced by a fixed notice. Every step SHALL run in time linear in its input.
9. THE report SHALL NOT contain command output or log text.
10. A verdict the app does not recognise SHALL count as "did not run", never as caught.
11. Per rabbit and gate, the verdict across seeds SHALL be caught if any seed caught it, otherwise escaped if any seed let it escape, otherwise did not run. The result SHALL NOT depend on the order of the answers.
12. Control rabbits (id starting `ctl-`) SHALL be left out of the counts.
13. A verdict of "did not run" on either night SHALL NOT be reported as a change. THE report SHALL count such verdicts of paired rabbits on a "Not compared" line.
14. THE stored `report.json` SHALL stay small enough to read back whatever the number of rabbits: its per-rabbit lists SHALL be capped and the full counts stored beside them. A night with many escaped rabbits SHALL still be recognised as a valid night and usable as the previous night's baseline, and SHALL NOT be shown as having no report.

### R7. Failed nights

1. IF the drill exits non-zero, times out, cannot start, or writes no readable record, THEN THE app SHALL post a short failure report that names the category and the exit code, and SHALL keep the raw output in a log inside the night folder.
2. A failed night SHALL NOT be used as the previous night.
3. THE failure report SHALL NOT contain log text.
4. IF the output folder fails the check in R5.7, THEN THE night SHALL fail with the category `unsafe_output`, and THE app SHALL store nothing more for it.
5. IF a record is JSON nested too deeply, THEN THE night SHALL fail as `bad_record`.

### R8. Tools and agent

1. THE MCP server SHALL speak newline-delimited JSON-RPC 2.0 over stdio and answer `initialize`, `ping`, `tools/list` and `tools/call`.
2. THE server SHALL offer `run_nightly`, `latest_report`, `list_nights`, `get_night` and `check_config`.
3. IF a request is malformed, is JSON nested too deeply, or names an unknown method or tool, THEN THE server SHALL answer with a JSON-RPC error and keep running. No input line SHALL end the server.
4. `get_night` SHALL accept only an id of the form `YYYYMMDDTHHMMSSZ`, and SHALL refuse a night folder or report that fails the check in R5.7.
5. THE agent SHALL explain a night's result from the stored reports and SHALL NOT call `run_nightly` unless the user asks for a run in the same conversation.
6. THE skill SHALL describe how to read the report and what each section means.

### R9. UI (optional)

1. THE package SHALL include UI page source under `ui/` and a `package.json`. The page SHALL show the latest report and the list of nights through the app's own tools.
2. THE app SHALL work without the UI build: agent, cron, tools and report do not depend on it.

### R10. Stand-alone repository

1. THE package SHALL NOT import, and SHALL NOT refer by path to, the Red Rabbit source tree.
2. THE package SHALL use only the Python standard library at run time.
3. THE tests SHALL use a stand-in `redrabbit` module on a temporary `PYTHONPATH`, so no real drill and no kiro-cli runs.
