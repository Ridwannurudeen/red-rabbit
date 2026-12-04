# Design: Graveyard Shift

## Shape

```
app.json                      manifest (App Kit)
agents/shift-reporter.json    one agent: explains a night
skills/read-the-report/SKILL.md
server.py                     MCP server entry (stdio), the manifest's mcpServers command
graveyard_shift/
  config.py                   config schema, validation, network-path check
  scrub.py                    path, e-mail and secret scrubber, leak scanner
  records.py                  drill-record.json -> RecordView (verdicts per rabbit and gate)
  report.py                   comparison with the previous night, report text and JSON
  runner.py                   command builder, subprocess, lock, night folders, prune
  mcp_server.py               JSON-RPC 2.0 over stdio, five tools
  __main__.py                 `nightly`, `report`, `check-config` for a scheduler
ui/                           optional page source (React, built by the owner)
tests/                        pytest and hypothesis, with a fake `redrabbit` module
```

## Flow of one night

1. Load and validate the config (R4). Any failure stops here.
2. Check the output folder (R5.7). Take the lock (R5.5). Create `<out_dir>/nights/<id>/` and `<night>/drill/`, each checked after it is made.
3. Build the argument list and run `python -m redrabbit drill` with `--out <night>/drill`, no shell, a timeout, `stdin` closed (R3, R5).
4. Read `<night>/drill/drill-record.json` through the containment check and parse it into a `RecordView` (R6).
5. Find the previous valid night: the newest earlier good night whose record parses.
6. Build the report from validated fields, verify it with the independent check. Check all three destinations, then write `report.md` and `report.json` in the night folder and `latest-report.md` in the output folder.
7. Prune old nights, release the lock, return the report text.

If step 3 or 4 fails, a failure report is built from the category and exit code only (R7). If a containment check refuses anything, the night ends as `unsafe_output` and nothing more is stored (R7.4).

## Containment

`runner._check(root, path, kind)` walks every entry from the output folder down to the target with `lstat`. It refuses a symlink, a junction (any Windows reparse point whose tag names another place), an entry on the way that is not a folder, a leaf file with more than one hard link, an output folder whose real path differs from its own path, and a target whose real path is outside the output folder. Every write, delete and read uses it:

- **Write**: the destination and its `.tmp` staging file are checked. A plain single-link leftover `.tmp` is removed; the staging file is then created with `O_CREAT|O_EXCL` (and `O_NOFOLLOW` where it exists), checked by `fstat`, re-checked by identity, and moved over the destination with `os.replace`.
- **Read**: after the check, the file is opened and its `fstat` identity and link count must match what was checked.
- **Delete**: only a checked real night folder is deleted. On Windows the delete opens each entry through a handle with `FILE_FLAG_OPEN_REPARSE_POINT` and no `FILE_SHARE_DELETE`, decides from that same handle whether the entry is a reparse point, and removes it by setting delete-disposition on the handle; an entry swapped for a junction just before it is opened is seen as a link and only the link is removed. On POSIX the delete is an iterative walk over directory file descriptors opened with `O_NOFOLLOW`, each one compared with the `lstat` identity taken before it was opened; only the current directory is held, and the walk climbs back through `..` after checking the parent's identity (R5.11). On both systems the identity of the top entry must equal the one `_check` recorded, and the opened `nights` folder is pinned for the whole prune. Neither changes the mode of a link target or of a hard-linked file.

The write and read paths re-verify identity on the open handle (write: `fstat` of the staging file before `os.replace`; read: `fstat` of the opened file), and the delete acts through the handle it checked, so a process that can write in the output folder cannot turn a check-then-use window into a write, read or delete outside it. The remaining check-then-`os.replace` in the write path fails closed (FileNotFoundError, nothing written) rather than following a swapped ancestor.

## Verdict rule

Per rabbit and gate, over all seeds: `caught` if any answer is `CAUGHT`; else `escaped` if any answer is `ESCAPED`; else `did_not_run`. Any other verdict string, and a missing answer, is `did_not_run`. A gate counts as having run on a night when it appears in at least one answer of the record.

## Comparison rule

A rabbit pairs across nights by the key `(rabbit_id, patch_id)`. A gate pairs when it ran on both nights. For a paired rabbit and gate:

| Last night | Tonight | Result |
|------------|---------|--------|
| caught | escaped | fell asleep |
| escaped | caught | woke up |
| did_not_run | anything | not compared |
| anything | did_not_run | not compared |
| anything else | | no change |

A gate can run on a night and still not run for one rabbit. Then that rabbit's verdict is `did_not_run`, and nothing is reported for it except the "Not compared" count.

## Scrubbing

Amended for R6.8: the scrub is an allowlist. Three review rounds each found a new leak in a pattern-based scrub, so the design no longer tries to recognise what is bad. It keeps only what it can recognise as good, and drops the rest.

**Closed schema** (`records.py`, `report.py`, `verify.py`). Every field of a report except a claim is checked against a strict grammar or an enum: label, night id (`YYYYMMDDTHHMMSSZ`), hex commit, rabbit and promise ids, gate names, verdicts, failure category, counts and an optional integer `duration_secs`. A value that does not fit becomes a fixed placeholder (`unknown`, `[id]`, `repository`). No log text is stored.

**Claim** (`scrub.py`). The only free text. Steps: cut the text to 4,096 characters (per line, and 65,536 in all, for `scrub`); split it at every Unicode line break; fold each line (NFKD without accents, Cyrillic and Greek look-alikes to Latin, non-ASCII dropped) and cut from the first credential cue to the end of the line (`authorization`, `bearer`, `digest`, `cookie`, secret key names, `BEGIN`, URL credentials). The cue is looked for with the whole-word marks blanked, with every bracketed piece deleted, and with only the brackets deleted, so a `[x]` put inside a cue cannot split it; a word that holds a non-ASCII character or a backslash escape and sits next to `:` or `=` (or a look-alike of them) or a scheme word is a cue too. A cue with no value after it on its line (a folded header, `password:`) also drops the next line, and a line that starts with a separator is dropped whole. Square brackets that are not a whole-word mark are deleted from a word. A word that mixes letters and digits over 10 characters, or has more than two mixed runs, becomes `[x]`; a path that starts after another character (`-/etc`, `server1:/home`) becomes `[path]`; replace runs of two or more name words with `[name]`; keep a remaining word only when it is a number, a Python builtin, a word of the vendored wordlist (`wordlist.txt`), or a tracked path or `tokenize` name of the configured repository (`git ls-tree`, bounded). Other words become `[x]`, paths `[path]`, e-mail addresses `[email]`. Deny overrides allow: the user name, the home folder, and every folder name of a worktree, repository or output path are withheld even when they are ordinary words. There are no look-aheads and every step is linear.

**Independent verifier** (`verify.py`). It does not call the scrubber. It checks that text is printable ASCII (any line break other than a newline is a problem), holds no cue (also with marks and brackets removed; a mark that is not a whole word is a problem), absolute path, e-mail address or private value, and that every word is on the allowlist; and that report data fits the closed schema. It runs on the built report, in `_store` before anything is written, and in `_clean_read` on every stored report that is returned. It fails closed: a failing report is rebuilt with claims withheld, then replaced by a fixed notice.

Every pattern runs in time linear in its input: a match can only start where a run of its characters starts, and quantifiers that could give characters back are possessive. A stored report read back (up to 200,000 characters) is scanned with the same patterns.

## Hostile JSON

Every JSON decoder (config file, drill record, MCP line, stored `report.json`) catches `RecursionError` and fails closed with "nested too deeply". The MCP serve loop also answers any unexpected exception with a JSON-RPC internal error and keeps reading.

## Correctness properties

- **P1 (no bypass).** For every valid config, the command line contains `--confirm-credits` exactly once if `reviewer` is in the gates and zero times otherwise. It never contains `--kiro-cli` or `--reviewer-agent`. Validates R3.1, R3.2, R3.5.
- **P2 (gates come from the allowed list).** A config is accepted only if every gate is in `{examples, full, reviewer}`. Validates R4.7.
- **P3 (hostile paths rejected).** No config with a UNC path, device path, relative path, NUL byte, `..` in `spec`, or a spec that resolves outside the repository is accepted. Validates R4.2 to R4.9.
- **P4 (no write outside the output folder).** Every path the runner creates, writes, reads or deletes is inside `out_dir`, and no link, junction or hard-linked file under `out_dir` can redirect it. The drilled repository's file list and hashes are the same before and after a night. Validates R5.2 to R5.4, R5.7 to R5.9.
- **P5 (scrub is complete and stable).** For any text, `find_leaks(scrub(text))` is empty, the output is printable ASCII, and `scrub(scrub(text)) == scrub(text)`. Every leak form found in review (a credential before a colon or `=`, a header name after a credential, look-alike header names, a Digest `response=`, a secret that is a dictionary word) is a regression test. Validates R6.8.
- **P6 (report has no leaks).** For any record with hostile claims and ids, the finished report passes `find_leaks`, and a full name or one-segment root path in a claim does not reach it. Validates R6.8, R6.9.
- **P7 (counts add up).** For every gate, caught + escaped + did_not_run equals the number of counted rabbits, and each number equals a direct count of the record. Validates R6.1.
- **P8 (order does not matter).** Shuffling the answers of a record does not change the verdicts. Validates R6.11.
- **P9 (comparison is sound).** A rabbit listed as fell asleep was caught last night and escaped tonight by the same gate, a rabbit listed as woke up escaped last night and is caught tonight, and the same pair is never in both. A did_not_run verdict on either night is never a change, and the "Not compared" count equals the number of such verdicts. Comparing a record with itself gives no change. Validates R6.3 to R6.5, R6.13.
- **P10 (unknown is never caught).** A verdict string outside `CAUGHT` and `ESCAPED` counts as did_not_run. Validates R6.10.
- **P11 (failed night is not a baseline).** A night with no readable record is skipped when the previous night is chosen. Validates R7.2.
- **P12 (server survives bad input).** For any byte line sent to the server, JSON nested too deeply included, it answers with valid JSON or nothing (for notifications) and keeps reading. Validates R8.3.
- **P13 (night ids are closed).** `get_night` accepts only ids of the form `YYYYMMDDTHHMMSSZ`, so no id can name a path outside `nights`, and it refuses a night folder or report that is a link, a junction or a hard-linked file. Validates R8.4.
- **P14 (manifest is limited to documented fields).** The manifest keys are a subset of the documented set, and no file in the package contains an approval bypass. Validates R1.1, R2.3.
- **P15 (hostile input fails closed and fast).** A config, record or line that is JSON nested too deeply is rejected with a clear message, and scrubbing or checking a 200,000-character hostile text, or parsing a record of 5 rabbits of 800 words each with many worktree paths, finishes within 2 seconds. Validates R4.12, R6.8, R7.5, R8.3.

## Decisions and trade-offs

- **Cron runs the agent, not a bare script.** The manifest `crons` entry carries a `message`, so the cron is a message to the agent. Approval is per tool call by default, so the owner approves `run_nightly` (or runs the script entry from the OS scheduler, which needs no model request). The app never sets auto-approval. The cost is that the unattended nightly run needs either the owner's approval or the OS scheduler.
- **Config in a file, not tool arguments.** The model cannot change the repository, gates or credit use by a tool argument. This gives up convenience for a smaller attack surface.
- **Own aggregation of seeds.** The app reads raw answers rather than the rendered map, so the counts do not depend on map layout. The rule is stated above and tested.
- **Report from structured fields.** No log text enters the report, so a hostile repository cannot place text in the posted message except through the short claim, which is cut to the allowlist and truncated.
- **Stored `report.json` is bounded.** The per-rabbit lists in `report.json` (`got_through`, `fell_asleep`, `woke_up`) are capped at `MAX_ITEMS`, with the full counts stored beside them as `*_count`. The file a later night reads back to decide whether the night is a valid baseline, and that `list_nights` reads for its counts, therefore stays small however many rabbits escape, so a large night is never misread as "no report". The posted report text still shows every total in full.
- **Stdlib only.** The server is a small JSON-RPC loop, not an SDK, so the package installs with no dependency.

## Containment install and lock

Before the drill, `runner.build_containment_command` gives `[python, -m, redrabbit, containment, install, repo]`. It runs in the night folder with the same limits as the drill (R5.10), and its failure ends the night before the drill with a log that begins `containment install exit N` or `containment install timeout after Ns`. The lock is a file created with `O_EXCL` holding the process id (R5.14).

## Runner module contract

Public: `RunnerError`, `UnsafePathError`, `build_command`, `build_containment_command`, `allow_for`, `nights_dir`, `new_night` (tries 120 consecutive seconds), `list_night_ids`, `previous_valid`, `prune`, `NightResult`, `run_nightly`, `latest_report_text`, `list_nights`, `get_night` and the constants `CONFIRM_FLAG`, `LOG_TAIL`, `LOCK_GRACE_SECS`, `RECORD_NAME`, `CONTAINMENT_TIMEOUT_SECS`, `MAX_REPORT_CHARS`, `WITHHELD`. The frozen tests also call `_check`, `_write`, `_night_ok`, `_rmtree`, `_rmtree_posix` and, on Windows, the handle helpers; those names and the patchable module-level `scrub`, `passes` and `build_failure_report` are part of the contract. See `CODE-MAP.md` in the rewrite evidence folder for callers.