# Implementation Plan: report

## Overview

Implementation language: Python 3.12. Standard library, `pytest` and `hypothesis==6.150.0` only. The existing `.venv` is used and nothing is installed.

All new code goes in two new packages: `skeleton/redrabbit/report/` (the shell, the drill, hardener, spot and how pages, the command `python -m redrabbit.report`) and `apps/guarddrill/guarddrill/report/` (the Guard_View, the guard page, the command `python -m guarddrill.report`). Tests go in `skeleton/tests/` (`test_report_*.py`, `_report_*.py`, the folder `golden_report/`) and in `apps/guarddrill/tests/` (`test_report_*.py`, the golden `golden/report-guard.golden.html`). The skeleton never imports from `apps/`.

The plan edits no file of another lane. The design lists the Off_Limits_Files: the planter's, the wiring's and the hardener's, including `skeleton/redrabbit/__main__.py`, `replay.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `records.py`, the root `README.md`, `skeleton/README.md`, `apps/line/README.md`, `apps/guarddrill/README.md` and both `pyproject.toml` files. No task registers `report` in `python -m redrabbit`: the command runs as `python -m redrabbit.report`, and the one-line registration is a join step for the owner after the hardener merges (design D1).

Rules for every task:

- Every `open()` and every file write passes `encoding="utf-8"`. Every file the plan writes is UTF-8 with no byte order mark and LF line endings. Subprocesses use argument lists, never `shell=True`, with `encoding="utf-8", errors="replace"`.
- The only subprocess call of the new code is `git show` in `gitblob.py`. No task starts `kiro-cli`, runs a test of another project, or makes a network request.
- Throwaway folders and repositories go under `tempfile.mkdtemp()`, never inside the repository and never under OneDrive.
- Any Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`. Every other Hypothesis test uses `@settings(max_examples=100, deadline=None)`. Each Hypothesis test carries the comment `Feature: report, Property <n>: <title>`.
- Strings from a record reach markup only through `text.h` and `text.pre`. No other module calls `maphtml.esc` or `html.escape`.
- Template text holds no digit. A number that the builder computes goes through `NumberLedger.count`.
- Colour, spacing and type values live in `tokens.py` only. Rules in `layout.py` use `var(--rr-...)`.
- Windows 11 with PowerShell is the primary platform and Linux must also work. A test that needs something the host lacks is skipped with a stated reason.
- Every task is required. A group is a numbered heading and never a checkbox. The Driver's task is the last task of the last group.

## Tasks

### 1. Shell foundations: redaction, text, tokens, layout, page frame and scan

- [x] 1.1 Create the package, `redact.py` and `text.py`
  - Superseded by group 7: the pattern list below is replaced by the allowlist of Requirement 15.
  - Create `skeleton/redrabbit/report/__init__.py` (docstring only) and `skeleton/redrabbit/report/README.md` (what the package does, the two entry points, the privacy rule; later tasks extend it).
  - Create `redact.py` with the `PATTERNS` tuple and `redact(text)` of the design table (`file_url`, `win_drive`, `unc`, `posix_abs`, `tilde`, `email`, `credits_plan`, `credits_ratio_used`, `credits_used`, `credits_of`, `credits_colon`, `url`, `js`), applied in that order, with no allowlist of system paths, the credit patterns case-insensitive and tolerant of any run of whitespace, with the fixed tokens `<path>`, `<email>`, `<credits>` and the U+200B defusing of `https?://` and `javascript:`.
  - Create `text.py` with `h`, `pre` and `NumberLedger`. `h` is `maphtml.esc(redact(value))` and is the only call of `maphtml.esc` in the package.
  - Create `skeleton/tests/test_report_redact.py` with positive and negative examples: a Windows drive path, a UNC path, `file:///C:/x`, `/opt/alice/project`, `/usr/bin/env`, `/home/x/y`, `/Users/x`, `~/x`, `~bob/x`, an e-mail, `Credits (32.50 of 50 covered in plan)`, `CREDITS  (1 OF 2)`, `CREDITS (1 of 2)`, `0.49/4000 credits used`, `3 Credits Used`, `https://a.b/c`, `javascript:alert(1)`; a defused URL that `posix_abs` must not re-read as a path; and negatives that must stay unchanged (`http` inside a word, `a:/b` preceded by a letter as seen by the `win_drive` pattern alone, which must not read an embedded drive, the word `credits` alone, text with no path, address or credit figure). Positives through the full `redact`: a POSIX path after `:` needs one segment (`cwd:/tmp` gives `cwd:<path>`, `source:/home`, `work:/Reports`, `xa:/b` gives `xa:<path>`), and `Credits (Acknowledgements)` stays text. There is no unchanged-system-path case: `/usr/bin/env` is redacted.
  - Review fix of groups 1 and 2: a `/` after a backtick, a typographic quote or any bracket (closing and angle brackets included) opens a path (`<b>/opt/x`, `` `/opt/x` ``, `f(a)/home/x`), except the `</` of a closing HTML tag; a path inside backticks is one token, spaces included; the pattern table of the design says the same, and the credit denominator, the URL defusing, idempotence and the `win_drive` negative stay.
  - _Requirements: 13.1, 13.2, 13.6, 15.1, 15.2, 15.3, 15.4, 15.10_

- [x] 1.2 Create `tokens.py` and `layout.py` and their tests
  - `tokens.py`: the light and dark values of the design table (colours, spacing `--rr-space-1..5`, type `--rr-text-0..4`, `--rr-measure`, `--rr-font`, `--rr-mono`), `PAIRS` as data, `css_variables()` with the dark scheme in `@media (prefers-color-scheme: dark)`, and `resolve(scheme, token)`.
  - `layout.py`: `stylesheet()` with the rules for the classes of the design (`rr-table`, `rr-cell`, `rr-cell--escaped`, `rr-cell--neutral`, `rr-label`, `rr-pre`, `rr-evidence`, `rr-answer`, `rr-card`, `rr-nav`, `rr-reveal`, `rr-legend`), the focus outline of `summary` and links, the stacked table below `40em` where `.rr-label` (an escaped text node at the start of each cell, no `data-label` and no `attr()`) is hidden on a wide viewport and shown as a block above the cell content, and `.rr-pre { overflow-x: auto }`. Every colour, size and space is `var(--rr-...)`. No `@font-face`, `@import`, `url(` or animation. The accent appears in the `rr-cell--escaped` rule and its text only.
  - Create `skeleton/tests/test_report_tokens.py`: every `PAIRS` entry in both schemes meets its minimum with `maphtml.contrast_ratio` (4.5 text, 3.0 border); `layout.py` and the Stylesheet hold no `#rrggbb`, `rgb(`, `hsl(` or colour name outside `tokens.py`; the Stylesheet holds `prefers-color-scheme: dark`, `40em` and none of `@font-face`, `@import`, `url(`, `@keyframes`.
  - _Requirements: 18.4, 18.5, 18.6, 18.7, 18.8, 18.9, 18.10, 19.1, 19.2, 19.3, 19.5, 19.6_

- [x] 1.3 Create `plan.py`, `sources.py` and `shell.py` and their tests
  - `plan.py`: `SitePlan`, `DrillSource`, `HardenSource`, `SpotInput`, `Card`, `SourceInfo`, `BuildContext`, `Provider` (protocol), `SiteFiles`. Frozen dataclasses, no I/O.
  - `sources.py`: `SourceFile`, `read_source`, `run_id`, `work_tree_root` (walks parents for a `.git` entry, starts no process), `repo_relative`. `location` is a relative path with `/` or the words `held outside the repository`.
  - `shell.py`: `Page`, `link`, `render` with the frame of the design: doctype, `<html lang="en">`, charset, color-scheme, viewport, the CSP (with `script-src 'sha256-...'` only when the page carries a script), `<title>`, the one Stylesheet link, `<header>` with `<nav>`, `<main>`, `<footer>` with the link to `how.html`. Links are `name.html` or `<Base_Url>name.html`. The shell writes no `<h1>`.
  - Create `skeleton/tests/test_report_shell.py`: `lang`, one `<title>`, landmarks, CSP text with and without a script, no `<base>`, link building with and without a Base_Url, `repo_relative` inside and outside a temp tree with a `.git` folder.
  - _Requirements: 4.3, 4.4, 12.1, 12.2, 14.3, 14.4, 15.7, 18.1, 18.2_

- [x] 1.4 Create the Output_Scan
  - The privacy part is superseded by group 7 (task 7.5): the two assertions of Requirement 15.8 replace the private patterns.
  - Create `scan.py` with `Violation` and `violations(files)` of the design: `<script` other than the one `SPOT_SCRIPT` inline script, `http://` and `https://` other than the Repo_Url, the `file_url`, `win_drive` and `unc` patterns anywhere and the `posix_abs`, `tilde`, `email` and `credits_*` patterns in the text nodes of a Page (a tokenizer pass), `file://`, `javascript:`, forbidden elements, a `<link>` other than the Stylesheet, `on...=`, `style=` and `data-*` attributes found inside `<[^>]*>` tags, `attr(`, `@import`, `@font-face` and `url(` in the Stylesheet, a colour literal in a Page, a byte order mark, a CR. It reports file name and construct. Review fix of groups 1 and 2: the manifest is read as JSON and every decoded key and string is checked for every private pattern, URL construct and `<script` (a manifest that does not parse is a violation), and the Stylesheet and every other file that is not a Page are checked for every private pattern in their whole text. Final fix: every private pattern is also read in the decoded text (character references decoded) and in every decoded attribute name and value of a Page; only the `href` of a link that the site generates (the Base_Url of the build and a Page of the site, the exact Stylesheet link, the one README anchor of `how.html`) is exempt, and the command passes its validated `--base-url` to the scan (Requirement 15.8).
  - Create `skeleton/tests/test_report_scan.py`: each construct planted in a copy of a good file is reported with its name; a good file passes; the `SPOT_SCRIPT` constant (task 3.5) holds none of `fetch`, `XMLHttpRequest`, `eval`, `innerHTML`, `document.write`, `location`, `http` and is at most 1000 bytes (this test is skipped with `spot page not built` until task 3.5).
  - _Requirements: 14.5, 14.6, 15.8_

- [x] 1.5 Write property test for redaction
  - Rewritten for the allowlist by task 7.7.
  - File: `skeleton/tests/test_report_redact.py`.
  - **Property 3: Redaction is idempotent and removes what it names**
  - **Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.10**

- [x] 1.6 Create the test support and strategies
  - Create `skeleton/tests/_report_support.py` (a small valid Drill_Record builder, a Harden_Record dict builder with the keys of the hardener data model, a temp-folder fixture that asserts no `OneDrive` in the path, a helper that parses a Page with `html.parser`, and `make_repo(tmp)`: `git init`, then repo-local `user.name` `Red Rabbit Test`, `user.email` `test@example.invalid` and `commit.gpgsign` `false` set with argument-list git calls before the first commit, every call with `encoding="utf-8", errors="replace"`, no `shell`, and an environment with `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` set to `os.devnull`, so no global git configuration is read and no network is used) and `skeleton/tests/_report_strategies.py` (the alphabet of Property 1 including `/opt/alice/project`, `/usr/bin/env`, `file:///x`, `~/x`, `~bob/x`, `\\host\share`, `CREDITS  (1 OF 2)` and `3 credits used`, strategies for Drill_Records through `drill_record_from_dict`, for Harden_Record dicts, and for patches and base texts).
  - Create `skeleton/tests/golden_report/README.md`: the files are the stored output of `test_report_golden.py`, regenerated by hand only.
  - _Requirements: 21.7, 21.8, 21.9, 21.14_

- [x] 1.7 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 2. Drill pages, build, output folder and the command

- [x] 2.1 Create the cell, map page and index builders
  - `cells.py`: the map cell with ids `row-<r>` and `cell-<r>-<c>`, the class `rr-cell--escaped` when `cell.escaped > 0` and `rr-cell--neutral` otherwise, a leading `<span class="rr-label">` text node with the escaped gate name (no `data-label`, no `attr()`, no other attribute for the label), the Evidence_Block (clause, bug shape, situation when not empty, diff in `<pre class="rr-pre">`, each answer), the legend. Read `RowView.not_tested` and `CellView.note` with `getattr(..., "")`. Review fix of groups 1 and 2: the criterion text of a row and the clause of an Evidence_Block go through `text.criterion`, which shows `**strong**` and inline code as `<strong>` and `<code>` after redacting the whole text, escapes each fragment with `h`, keeps every other character as text, and shows the plain visible text when a delimiter would split private text (Requirement 6.10, design D24).
  - `drillpage.py`: the map page of the design (`<h1>`, header list, legend, table, gate lines). Verdicts come from the Map_View only.
  - `index.py`: the index page and the cards. The date is `started_at[:10]` when it matches `\d{4}-\d{2}-\d{2}`, else the whole text. The card takes its gates from `MapView.columns` and its ratings and counts from `MapView.gate_lines`, in that order, and never calls `promisemap.gate_ratings`. The header list shows the fixed text `reviewer settings are not published` and never reads the reviewer agent name, config path, model or trusted tools.
  - Create `skeleton/tests/test_report_cells.py`: the order of the Evidence_Block parts; a diff with markup characters; a rabbit in the `(not in spec)` row; a stand-in view that holds `not_tested` and `note` text.
  - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.7, 5.8, 5.9, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 13.7, 15.6, 17.2, 17.5_

- [x] 2.2 Create the how page, the build function and the manifest
  - `howpage.py`: the sections of the design (the one fixed rebuild command with `--check` built from flag names, `--out docs` and repo-relative locations, sources, a fixed non-runnable summary for each kind of record and no `commands`, `kiro_cli_prefix` or engine command of any record, versions, Kiro features and the README link or the text `README.md`, the privacy note, the file hashes except its own).
  - `build.py`: `build_site(plan)` builds the Pages, the Stylesheet, `.nojekyll`, builds `how.html` with the hashes of the other files, then builds `rr-site.json` (`format`, `files` by name with `bytes` and `sha256`, `sources`; sorted keys, indent 2, final LF). The function is pure.
  - Review fix of groups 1 and 2: the rebuild command is a PowerShell line with every value single-quoted, the effective `--title`, `--base-url` and `--repo-url`, and a labelled positional placeholder for each value that the page cannot show exactly (Requirement 12.6, design D25); the manifest holds each location after `redact` and the checked kind, Run_Id and sha256 of the input bytes (Requirement 15.7); a provider is of kind `guard` and emits exactly the `guard-<n>.html` pages that its own cards announce (Requirement 1.13).
  - _Requirements: 4.1, 4.2, 4.6, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 16.2, 16.3, 16.4, 16.5_

- [x] 2.3 Create the output folder module
  - `outdir.py`: `check_out_folder` (accept a folder outside every working tree, accept `<root>/docs` inside one, refuse every other folder inside a working tree, refuse `.git`, refuse a non-folder, refuse a foreign file in the way of a Site name; validate a previous `rr-site.json` strictly before any write or delete: exact manifest schema, each listed name one of the generated flat names, no separator, `..`, drive or UNC form, resolving after symlink and reparse-point resolution to an immediate child of the resolved Out_Folder; refuse with exit code 2 and nothing touched on any failure; refuse an Out_Folder or target file that is a symbolic link or Windows reparse point, tested with `os.lstat` and `st_file_attributes & 0x400`), `write_site` (a staging file of its own prepared with `outfiles.write_text_file`, then its own `os.replace` after the checks of the target; `rr-site.json` last, stale files of the previous manifest removed after the new files), `compare_site` for `--check`.
  - Review fix of groups 1 and 2: the names of the new Site are checked against the flat names before any path is joined (Requirement 3.14); the identity of the Out_Folder, or of its nearest existing parent, is pinned at the check and checked before and after every write and before every delete and retry (Requirement 3.15); a write that adopts a name only because the previous manifest lists it is not enough, so the final fix of ownership (task 2.3, final fix): `preflight` returns a prepared state that holds what each target was (absent, or a regular file with its identity, size and sha256, read without following a link), `write_site` accepts only that state and checks each target against it before every overwrite, stale delete, manifest replacement, rollback delete and retry, and the command passes the state from `preflight` to `write_site` (Requirements 3.15 to 3.17, design D26); a failed write takes back the new files that the run created (names that were absent at the preflight) and still verifiably owns (Requirement 3.16); the remaining race of one system call is stated (Requirement 3.17, design D26); the `--check` preflight refuses only a bad name and a link.
  - Create `skeleton/tests/test_report_outdir.py`: examples on temp folders and on a temp tree with a `.git` folder (accept `docs/`, refuse `src/`, refuse `.git/x`, a foreign `README.md` is kept, a foreign `index.html` refuses, a stale `map-3.html` is removed, a second build changes no byte, `--check` after a hand edit, and `--check` reporting an extra file). Add manifests that name `../README.md`, a name with a separator, a drive form, a UNC form and a reparse-point target (a symbolic link, or a junction made with `cmd /c mklink /J` on Windows, skipped with a stated reason when the OS refuses to make one), each proving exit code 2, nothing written or deleted, and a tracked file outside the Out_Folder byte-identical afterwards.
  - _Requirements: 1.14, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 21.13_

- [x] 2.4 Create the command line
  - `cli.py` and `__main__.py`: `build_parser(guard=False)`, `main(argv, providers=None)`, the check order of Requirement 1.10, the exit codes, the `--guard` refusal message that names `python -m guarddrill.report`, the `--guard-label` refusal on both commands (exit 2, nothing written, message that labels are generated as `Guard <n>`; no flag sets a label), the `ProviderLoader` parameter (`Callable[[], Sequence[Provider]]`, called at check order step 3 after the `--harden` files; the skeleton never sees a `--guard` string), the `--title`, `--base-url` and `--repo-url` checks, the print of each file written and the number of Pages, `--check`. The hardener and spot inputs are plugged in by tasks 3.2 and 3.5; until then the command refuses `--harden` and `--spot` with `not built yet` and a test pins that text (removed by those tasks).
  - Create `skeleton/tests/test_report_cli.py`: each fault of the design's error table gives its exit code and writes nothing (checked by listing the Out_Folder); a good run writes the Site; `--check` exits 0 and 1; a `--guard-label` attempt on the Report_Command writes nothing and exits 2; a run with a stand-in `PATH` that holds no `kiro-cli` starts nothing. Review fix of groups 1 and 2: `--check` with only the manifest missing, or with a foreign file at a Site name, exits 1 and lists the differences, and a malformed manifest or a link still exits 2; a failed write prints the outputs it left on standard output and the new files it took back or left on standard error.
  - _Requirements: 1.1, 1.2, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.14, 2.1, 2.2, 2.3, 2.5, 2.6, 4.5, 4.7_

- [x] 2.5 Write the golden tests for the first pages
  - Create `skeleton/tests/test_report_golden.py` with the byte-for-byte goldens for the index, the map page, the how page, the Stylesheet and the manifest, built from a small fixed Drill_Record in `skeleton/tests/golden_report/`. The fixed record holds a criterion with `**strong**` and inline code, so the map golden shows `<strong>` and `<code>`, and the how golden shows the PowerShell rebuild command. Hardener, spot and guard goldens are added by tasks 3.2, 3.5 and 4.4.
  - _Requirements: 21.1_

- [x] 2.6 Write property test for map fidelity
  - File: `skeleton/tests/test_report_props.py`. The oracle counts verdicts straight from `record.answers` and `record.rabbits`.
  - **Property 5: Every cell and number of a map page equals the record**
  - **Validates: Requirements 5.4, 6.1, 6.2, 6.3, 6.7, 17.1, 17.2, 17.7**

- [x] 2.7 Write property test for the output folder
  - File: `skeleton/tests/test_report_outdir.py`. A stateful test over builds into one temp folder with generated foreign files and generated hostile previous manifests (names with `..`, separators, drive and UNC forms).
  - **Property 11: The output folder rules hold for any sequence of builds**
  - **Validates: Requirements 1.14, 3.1, 3.2, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 16.5**

- [x] 2.8 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 3. The hardener page and the spot the rabbit page

- [x] 3.1 Create the Harden_Record reader and its tests
  - `hardenread.py`: `HardenView`, `HoleView`, `ProofView`, `FreshView`, `FreshRunView`, `HardenError`, `load_harden(data)`. It checks the keys of the design table and no others, never reads the private keys, raises with a key path, refuses a CLOSED promise with a proof that is not `passed`. It imports nothing from `redrabbit.hardener`.
  - Create `skeleton/tests/test_report_hardenread.py`: a valid record; each used key missing or of the wrong type; a wrong version; an unknown state; a repeated promise id; private keys present with any value are ignored; the conditional compatibility test with `redrabbit.hardener.hardenrecord.load_file` (skipped with `hardener not merged` until the module exists).
  - _Requirements: 8.9, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 15.6_

- [x] 3.2 Create the hardener page and plug it into the build and the command
  - `hardenpage.py`: the sections of the design with the record's state words, the failing proof, the four proofs, the computed test diff shown only when the file beside the record exists and its sha256 equals `diff.sha256` (else the fixed sentence), the fresh rabbits and their runs, the back-links to `map-<n>.html#cell-<r>-<c>` and `#row-<r>` when `record_sha256` equals the sha256 of a `--drill` record, else the fixed sentence, and the fixed sign-off note. Wire `--harden` into `cli.py` (check order step 3 and 4) and the index card of Requirement 5.5; remove the `not built yet` refusal for `--harden`.
  - Add the hardener golden to `test_report_golden.py` from a small fixed harden record (one CLOSED, one NOT CLOSED, one NOT RUN) and a matching drill record.
  - _Requirements: 5.5, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.10, 8.11, 15.6, 21.1_

- [x] 3.3 Write property test for hardener fidelity
  - File: `skeleton/tests/test_report_props.py`.
  - **Property 6: No page shows a hardener state the record does not hold**
  - **Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.7, 8.8, 8.9, 8.10, 17.3**

- [x] 3.4 Write property test for the Harden_Record reader
  - File: `skeleton/tests/test_report_hardenread.py`.
  - **Property 13: The Harden_Record reader accepts what it should and names what it rejects**
  - **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 9.5**

- [x] 3.5 Create the spot modules, the spot page and plug them in
  - `gitblob.py`: `read_blob(repo, base_commit, path)` as in the design (argument list, `shell` false, `encoding="utf-8", errors="replace"`, timeout 30, `None` on any failure, output cap). It is the only subprocess call of the package.
  - `spot.py`: `parse_patch` (one file, several files, new and deleted files skipped, binary patches skipped, the `\ No newline` marker) and `build_round` with the candidate rule and the two hashes of the design. Pure given the injected `read_blob`.
  - `spotpage.py`: the page, `SPOT_SCRIPT` (at most 1000 bytes), `script_hash()`, the rounds with option A and option B numbered by position, the question, the reveal `<details class="rr-reveal">` with the answer, the diff, the claim, the criterion (through `text.criterion`) and the verdict words from the Map_View. The renderer writes `<script>`, `SPOT_SCRIPT` and `</script>` by concatenation with no added newline or indentation, and `script_hash()` is computed from `SPOT_SCRIPT.encode("utf-8")`. The page works with no script.
  - Wire `--spot`, `--rabbits` and `--repo` into `cli.py`: read the Rabbit_Folder with `manifest.parse_manifest`, compare each diff with the patch of the Drill_Record rabbit of the same id (a difference or an unknown id exits 2 naming the rabbit), build the rounds, exit 2 with each rabbit's reason when none could be built; remove the `not built yet` refusal for `--spot`.
  - Create `skeleton/tests/test_report_spot.py`: `parse_patch` cases; `build_round` on fixed texts; `read_blob` on a real temp git repository (committed file, missing path, missing commit, a path with `..`); the CLI faults of Requirement 11.7 and 11.11. The real-git tests build their repository with `_report_support.make_repo` (fixed repo-local `user.name` and `user.email` set by argument-list git calls before the first commit, no global git configuration, no network). Add a test that extracts the raw text between `<script>` and `</script>` of the final spot Page and checks it equals `SPOT_SCRIPT` and that its sha256 equals the `script-src` hash of the CSP. Add the spot golden to `test_report_golden.py`.
  - _Requirements: 1.7, 1.9, 2.4, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 11.11, 11.12, 14.8, 21.1, 21.7, 21.11_

- [x] 3.6 Write property test for the decoy
  - File: `skeleton/tests/test_report_spot.py`. The pure part runs 100 examples with an injected blob reader; the part that reads a real temporary git repository (built with `_report_support.make_repo`) uses `@settings(max_examples=10, deadline=None)`.
  - **Property 9: A decoy is a real, unchanged slice of the same file**
  - **Validates: Requirements 11.2, 11.4, 11.5, 11.6, 16.6**

- [x] 3.7 Write property test for no leak before the reveal
  - File: `skeleton/tests/test_report_spot.py`. The test checks the rendered state: the visible text of each round with the closed `<details class="rr-reveal">` removed holds none of the answer strings, and the round ids, option ids, option order of the markup, file path label and summary text do not encode which option is the rabbit. It does not claim that the markup hides the answer (the static markup holds it, design D21). The spot Page holds exactly one script, and its CSP `script-src` hash equals the hash of those bytes.
  - **Property 10: Nothing of the answer shows before the reveal**
  - **Validates: Requirements 11.3, 11.8, 11.9, 11.10, 14.3, 14.8**

- [x] 3.8 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 4. Guard Drill pages and `python -m guarddrill.report`

- [x] 4.1 Create the Guard_View
  - Create `apps/guarddrill/guarddrill/report/__init__.py` (docstring only) and `README.md` (the command, the label rule, what the page leaves out and why).
  - `guardview.py`: `CaseView`, `CellGuard`, `RuleRow`, `LayerLine`, `GuardView`, `build_guard_view(record, label)` of the design. It walks `guardmap._contributions` once, takes the words and their order from `_CELL_LETTERS` and `_CTL_LETTERS`, takes the action from the case family and kind through `action_wording` (the engine rabbit's `claim` is never read), sets the layer evidence line to `probe answers only` only when every answer for that layer's cases is a probe answer, and rates each layer with `redrabbit.promisemap.gate_rating`. The dataclasses have no field for a payload, a command, a matcher, a `guard_file`, a `rule_id` or a Finding message.
  - Create `apps/guarddrill/tests/test_report_guard.py` with a pin test of every imported name (`COLUMNS`, `LAYERS`, `_contributions`, `_CELL_LETTERS`, `_CTL_LETTERS`, `render_map`, the six Outcome constants) and the Guard_View counts against the table of `render_map` on a stored fixture record.
  - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.6, 10.8, 10.9, 10.10, 20.5, 20.6_

- [x] 4.1a Rewrite `guardview.py` from this spec and its tests
  - Rewrite the module in place from Requirements 10.1 to 10.18 and the design above, with the public names, signatures and return shapes unchanged. The tests are frozen, and the site `--check` result must be the same as before the rewrite.
  - _Requirements: 10.1, 10.13, 10.14, 10.15, 10.16, 10.17, 10.18_

- [x] 4.1b Review fix of the rewrite
  - Keep the order in which a cell first recorded its other words when they are filtered for the sort (Requirement 10.14), and add a test in a new test file. The existing tests stay frozen.
  - _Requirements: 10.14, 10.15, 10.17_

- [x] 4.2 Create the guard page and the provider
  - `guardpage.py`: the page with the legend, the table (`row-<r>`, `cell-<r>-<c>`, a leading `rr-label` text node per family (no `data-label`), the class `rr-cell--escaped` when the cell holds LET THROUGH, else neutral), a `<details>` per non-empty cell with one entry per case (family, kind, the action in words, CLI word, IDE word, layer that decided, source; never the raw `reason` or `deciding_step`), the layer lines with their rating, the list of cases whose CLI and IDE words differ, the `per documentation, not confirmed` label when `ide_confirmed` is false, the isolation line, and the fixed note of Requirement 10.12. No payload and no command text is written anywhere.
  - `provider.py`: `GuardProvider` that returns its `SourceInfo`, its `Card` (label, date, Run_Id, the layers that ran with rating and counts, a link) and its page `guard-<n>.html`.
  - Integration with the final report: the page and the card use the verdict cards, pills, full-width evidence rows, tokens and layout of the map Page (design, the guard Page paragraph); `layout.stylesheet(..., guard=True)` adds the guard map grid only when the Site holds a guard page; each layer line says what its execution evidence is, so a probe-only layer never reads as a decision.
  - _Requirements: 5.6, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.9, 10.10, 10.11, 10.12, 15.9_

- [x] 4.3 Create the Guard_Report_Command
  - `cli.py` and `__main__.py` of `guarddrill.report`: add `--guard` only. There is no `--guard-label`; both commands refuse it with exit 2 and a message that labels are generated as `Guard <n>`. Parse the `--guard` values once (`parse_known_args`), read each Guard_Record with `guarddrill.record.load_record` (a `RecordError` exits 2 naming the argument, the file and the path), build one typed `GuardProvider` per record with the generated label `Guard 1`, `Guard 2`, and call `redrabbit.report.cli.main(rest_of_argv, providers=load)` where `load` is a closure that owns the parsed sources (design D20), so no `--guard` value is lost between the two commands.
  - Create `apps/guarddrill/tests/test_report_guard_cli.py`: end to end on a stored fixture record into a temp folder; an end-to-end test that two `--guard` records give `guard-1.html`, `guard-2.html` and two guard cards on the index Page, labelled `Guard 1` and `Guard 2`; `--guard` on `python -m redrabbit.report` exits 2 and names `python -m guarddrill.report`; `--guard-label` on either command exits 2 with nothing written; a record that does not load.
  - _Requirements: 1.3, 1.5, 1.8, 1.13, 10.2, 20.4, 20.5, 21.15_

- [x] 4.4 Write the guard golden and the example tests
  - Create `apps/guarddrill/tests/golden/report-guard.golden.html` and the golden test in `test_report_guard.py`, built from a small fixed Guard_Record. Examples: the action shows as the fixed wording of the family and kind, the claim never shows, and the payload never does (a payload with a sentinel string must not appear anywhere in the output); `project_name`, a `guard_file`, a `rule_id`, a `command` and a Finding message, a `reason` and a `deciding_step` with sentinel strings must not appear; the IDE label; a cell with no case shows `-`. Add the guard-side sentinel markers to `apps/guarddrill/tests/test_report_guard_cli.py`: a distinct marker in `project_name`, `rule_id`, `command`, `matcher`, `reason`, `deciding_step`, a hook payload and an engine command (`GuardRecord.engine.commands`) of a fixture record, built into a Site through `python -m guarddrill.report`, and no generated file holds any marker.
  - _Requirements: 10.2, 10.7, 10.9, 10.11, 21.1, 21.10_

- [x] 4.5 Write property tests for the guard page
  - File: `apps/guarddrill/tests/test_report_guard_props.py`. Generate Guard_Records through `guarddrill.record.decode_record` of a generated dict (the Outcomes of gate rabbits must be consistent with their engine answers, so the strategy builds the engine answers first and lets `read_answer` fix the words). Also run Properties 1 and 2 over the guard page.
  - **Property 7: Every cell and case of a guard page equals the record**
  - **Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.6, 10.7, 10.8, 10.11, 17.4**

- [x] 4.6 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 5. Cross-page properties, scans and the lane rule

- [ ] 5.1 Write property test for escaping
  - File: `skeleton/tests/test_report_props.py`. Parse every generated Page with `html.parser`; compare text nodes and the attribute set with the fixed template attributes: every attribute of every Page has a fixed name and a fixed or positional value, and no Page holds `data-*` or `attr()` (Requirement 21.12).
  - **Property 1: Every record string appears only as `esc(redact(s))`**
  - **Validates: Requirements 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 15.5**

- [ ] 5.2 Write property test for forbidden constructs
  - File: `skeleton/tests/test_report_props.py`. Includes a generated `--title` and a valid `--repo-url`.
  - **Property 2: The output never holds a forbidden construct**
  - **Validates: Requirements 14.1, 14.3, 14.4, 14.5, 15.1, 15.2, 15.3, 15.8, 15.10**

- [ ] 5.3 Write property test for determinism
  - File: `skeleton/tests/test_report_props.py`. Shuffle the insertion order of the answers of a rabbit and the key order of every mapping in the Source_Records (the order of the `rabbits` list is part of the record and is kept as given), and run the command twice into two fresh temp folders; compare the file names and bytes of the complete Site, including every index card.
  - **Property 4: The same records give the same bytes**
  - **Validates: Requirements 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7**

- [ ] 5.4 Write property test for sourced numbers
  - File: `skeleton/tests/test_report_props.py`. Extract the visible text with `html.parser` (skip `<style>` and `<script>`), find each maximal digit run and check it against the digit runs of the Source_Record bytes and the NumberLedger of the build; also scan the template modules for a digit in a string literal that is not an id, a file name or a documented constant.
  - **Property 8: Every visible number is sourced**
  - **Validates: Requirements 17.5, 17.6**

- [ ] 5.5 Write property test for links
  - File: `skeleton/tests/test_report_props.py`. A site with every page type, with and without `--base-url`.
  - **Property 12: Every link and anchor resolves**
  - **Validates: Requirements 4.1, 4.3, 4.4, 4.8, 4.9, 6.5**

- [ ] 5.6 Write the accessibility tests
  - Create `skeleton/tests/test_report_a11y.py`: on every page of a site with all page types: `lang="en"`, one `<title>`, exactly one `<h1>`, the heading levels do not skip, each map cell and guard cell holds its Cell_Word as text, each `<details>` has a `<summary>`, the stacked-table media query is at `40em`, the dark scheme is selected by `prefers-color-scheme` only, and no page holds an image, a font or an animation. Every `PAIRS` entry is checked again here against both schemes.
  - _Requirements: 18.1, 18.2, 18.3, 18.4, 18.5, 18.6, 18.7, 18.8, 18.9, 18.10, 21.5_

- [ ] 5.7 Write the privacy test on the real record and the sentinel tests
  - Create `skeleton/tests/test_report_privacy.py`: build a Site from the real file `apps/line/acceptance-sample-b/drill-record.json` (read from the repository, not copied) and assert that no output file holds `C:\`, `C:/`, `Users`, `AppData`, `OneDrive`, `Temp\`, a drive-letter path, an e-mail address, or the user name that the record holds (the test reads the name from the record's own path strings, so the test needs no name of its own). Also assert that the how page shows `.kiro/specs/...` style relative paths only and the words `held outside the repository` for a record built from a temp folder.
  - Create `skeleton/tests/test_report_sentinels.py`: a distinct marker string put into each of `project_name`, `rule_id`, `command`, `reason`, `deciding_step`, a hook payload, an engine command (`DrillRecord.commands`, `kiro_cli_prefix`), a reviewer agent name, a reviewer config path, a reviewer model, a user name and a `--guard-label` attempt (refused, nothing written); no generated file holds any marker, and the map Page header holds the fixed text `reviewer settings are not published`. The guard-side markers live in task 4.4.
  - _Requirements: 6.6, 12.1, 12.2, 12.3, 15.5, 15.6, 15.7, 15.8, 21.6, 21.10_

- [ ] 5.8 Write the scope and import tests
  - Create `skeleton/tests/test_report_scope.py`: the literal tuple `OFF_LIMITS` of the design and the static planning check that reads the paths this tasks file declares as created or edited (the lines of the form "Create `path`" and "Edit `path`") and fails, naming the path, when one equals an entry, lies under a folder entry or matches a pattern; a scan that the package holds no `esc(` or `html.escape` outside `text.py`, no `subprocess` outside `gitblob.py`, no `os.environ`, no `socket`, `urllib`, `http.client`, `ssl`, no import of `guarddrill`, `redrabbit.planter`, `redrabbit.hardener` or of anything under `apps/`; the pin test of every imported name of the design (one assertion per name).
  - In `apps/guarddrill/tests/test_report_guard.py` add the same scan for the Guard_Site_Builder package, with the allowed imports of Requirement 20.5 (`guarddrill`, `redrabbit.report` and the pinned `redrabbit` names, nothing from `redrabbit.planter` or `redrabbit.hardener`).
  - _Requirements: 2.2, 2.3, 2.4, 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.7_

- [ ] 5.9 Write the conditional entry point test
  - In `skeleton/tests/test_report_cli.py`: a test that runs `python -m redrabbit report <arguments>` and `python -m redrabbit.report <arguments>` into two temp folders and compares the output bytes and the exit code. It is skipped with the reason `report not registered in __main__` until the owner adds the join step, and turns on by itself, with no test edit, when `report` is routed. No task edits `__main__.py`.
  - _Requirements: 1.4_

- [ ] 5.10 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 6. Documentation, the check path and the Driver build of the real site

- [ ] 6.1 Write the folder READMEs and the Driver runbook
  - Extend `skeleton/redrabbit/report/README.md` and `apps/guarddrill/guarddrill/report/README.md` with: the two commands with every flag; the exit codes; the Site_Folder rule and why it is `docs/`; the privacy rule and the three tokens; what the guard page leaves out; how `--check` proves the published site; the Driver runbook of task 6.3 (the commands in order); the optional join step for `python -m redrabbit report` (one line in `_dispatch`, to be added by the owner of `__main__.py` after the hardener merges); and the follow-up for the owner of the root `README.md`, whose Status section still says that the hosted report does not exist. State that none of this spec's tasks edits those files.
  - Create no file outside the two new packages and their test folders in this task.
  - _Requirements: 1.4, 3.1, 15.9, 20.1, 20.2, 22.7_

- [ ] 6.2 Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 6.3 Driver task: build the real site from the real records, check it, and commit it on a branch
  - The Driver runs this task by hand. A Kiro session and the test suite never run it. It starts no `kiro-cli`, spends no credit and makes no network request. It needs the planter's hole-gate drill record and the hardener's run on sample B, and the Guard Drill pass-mark records.
  - Step 1, find the records. The drill record of the hardener run is the file under `apps/line/acceptance-*-sample-b/` (or the folder the hardener's acceptance README names) whose sha256 equals `record_sha256` in `harden-record.json`; find it by hashing the candidates. The Guard_Records are the `guard-drill-record.json` files of the pass-mark run. If any of the three kinds does not exist yet, report which one is missing and stop; do not build the Site from another record.
  - Step 2, the guard records. Read each Guard_Record. Commit it only when a person confirms that it names no guard. Otherwise keep it outside the repository: the how page then shows `held outside the repository` with the sha256, and the build still uses the file from its outside folder. Labels are generated as `Guard 1` and `Guard 2` in the order of the `--guard` arguments; there is no label flag.
  - Step 3, create a new branch from the current lane branch (`git switch -c report-site`). Build into the Site_Folder at the repository root: `python -m guarddrill.report --out docs --drill <planter drill record> --harden <harden-record.json> --guard <Guard_A record> --guard <Guard_B record> --spot <planter drill record> --rabbits <its rabbit folder> --repo <the sample B repository> --repo-url <the repository URL> --title "Red Rabbit report"` with `PYTHONPATH` set as in the root README. `--base-url` is not needed for a project page served from `/<repository>/` because every link is relative. Create no `docs/README.md` and no other file in `docs/`: the folder holds only the Site files and `rr-site.json`, so that `--check` exits 0. The note that the folder is generated and must not be edited by hand lives in `skeleton/redrabbit/report/README.md`.
  - Step 4, check it against the records. Run the same command again with `--check`: it must exit 0. Run the Output_Scan on `docs/` (`python -c "from redrabbit.report import scan; ..."` through the `--check` path is enough; it runs in the command). `Select-String` the committed files for `C:\`, `Users`, `AppData`, `OneDrive` and the user name: no hit.
  - Step 5, check the numbers by hand against the records: for each drill, each cell count, each gate rating and the date on the index card; for the hardener, each state, each failing proof and each fresh verdict; for each guard, the counts of three rules against `guard-map.txt` of the same record; and every sha256 on the how page against `Get-FileHash`. Record each comparison in the branch commit message, not in `docs/` and not in the site.
  - Step 6, open `docs/index.html` from disk in a browser (`file://`). Confirm that the stylesheet applies (the CSP of the design allows `file:`), that every link works, that the map is readable at 360 CSS pixels wide with no horizontal page scroll, that the dark scheme reads well, that the spot page works with scripts off, and that the one inline script runs with scripts on. If a browser blocks the stylesheet on `file://`, record the browser and the CSP text and report it; the fix is one string in `shell.py` and a new golden, which a follow-up task makes.
  - Step 7, commit `docs/` on the branch. Do not push, do not merge and do not enable GitHub Pages. Report the branch name, the commit and every comparison of step 5.
  - Separate step, not part of this task: the maintainer enables GitHub Pages for the `/docs` folder of the default branch on Mon 30, after the branch is merged. No task, test or command of this spec does it.
  - _Requirements: 3.1, 12.1, 12.2, 14.7, 15.8, 16.1, 17.1, 17.2, 17.3, 17.4, 18.6, 22.1, 22.2, 22.3, 22.4, 22.5, 22.6, 22.7_

### 7. Privacy redesign: an allowlist replaces the pattern list (design call of 28 Nov)

Group 7 supersedes the pattern list of tasks 1.1 and 1.4. Where those tasks name `PATTERNS`, `_di.py`, the U+200B defusing or the `win_drive`, `posix_abs` and `credits_*` patterns, group 7 is what holds. Requirement 15, design D5, the Redaction and scan sections and Properties 3, 15, 16 and 17 are the contract.

- [x] 7.1 Amend the spec first
  - Rewrite Requirement 15 and add 13.8, 14.9, 16.8 and 21.16 to 21.18 in `requirements.md`; rewrite D5, the Redaction section, the scan note, Property 3 and add Properties 15 to 17 in `design.md`; add this group. Written before any code.
  - _Requirements: 13.8, 14.9, 15.1, 15.2, 15.3, 15.4, 15.8, 15.10, 15.11, 15.12, 15.13, 15.14, 15.15, 16.8, 21.16, 21.17, 21.18_

- [x] 7.2 Create the allowlist model
  - `allow.py` (the `Privacy` record, the active-record context, the atom lexer, the character set, the `allowed` and `scan_allowed` rules, the digest rule), `_words.py` (the vendored wordlist, data only) and `generator.py` (the Generator_Atoms, read with `ast` from the string constants of the Site_Builder's modules, docstrings excluded). No `re`.
  - _Requirements: 15.1, 15.11, 15.12_

- [x] 7.3 Rewrite `redact.py`, `text.py` and delete `_di.py`
  - `redact.py` is one linear pass with set lookups (chunks, tracked paths, atoms, credit lines, tokens) and no `re`. `text.visible_text` is `redact` and nothing else; `h`, `pre` and `criterion` keep their names. `_di.py`, `INVISIBLE_FORMATS`, `PATTERNS`, `PRIVATE_START`, `CONTROL_REPLACEMENTS` and the U+200B defusing are gone.
  - _Requirements: 13.8, 15.1, 15.2, 15.3, 15.4, 15.10_

- [x] 7.4 Record and read the Privacy_Record
  - `privacyfile.py` (Login_Names, Known_Private_Values, the Privacy_Sidecar reader that refuses a sidecar of another record), `tracked.py` (`python -m redrabbit.tracked`: the Tracked_List from `git ls-tree -r -z --name-only <base_commit>`, the Identifier_Set from `tokenize`, the sidecar writer; every git call goes through `_guard.run_git` and a repository that `_guard.reaches_network` names is refused, because the drill target is hostile), `SitePlan.privacy`, the `cli.py` read of the sidecar and `build_site` running inside `using(plan.privacy)`. The call of `tracked.write_sidecar` from the drill itself is task 7.9.
  - _Requirements: 2.1, 15.12, 15.13, 15.14, 16.8_

- [x] 7.5 Rewrite the privacy part of `scan.py`
  - The two assertions of Requirement 15.8 with no `re`; the colour scan fails closed for every attribute but `aria-label`, `title` and `alt`; `_is_colour_attribute` is gone; the `unc` raw-text false positive of the review (m2) cannot occur because the raw-text path check is gone.
  - _Requirements: 14.5, 14.9, 15.8_

- [x] 7.6 Fix the root location and the how Page
  - `build._checked_info` shows a location that holds only `/` or `\\` after redaction as `<path>`, whatever the string held; the PRIVACY section of `howpage.py` describes the allowlist, the tokens and the limit of Requirement 15.15 honestly; the sources locations are tracked.
  - _Requirements: 15.7, 15.15_

- [x] 7.7 Write the tests from the spec
  - `test_report_redact.py` (rewritten), `test_report_allowlist.py` (Properties 15, 16 and 17, the Privacy_Sidecar, no `re`), `test_report_round6.py` (every leak probe of the round-6 review), `test_report_privacy.py` (the real record, a Windows-style record with a fake user name); the other `test_report_*.py` files adjusted to the allowlist; `test_report_regex.py` removed (the regular expressions it tested are gone). Goldens stay byte for byte where the fixed record allows; a golden that must change is regenerated by hand and the reason is written in `REPORT.md`.
  - **Property 3**, **Property 15**, **Property 16**, **Property 17**
  - **Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.8, 15.10, 15.11, 15.12, 15.14, 21.14, 21.16, 21.17, 21.18**

- [x] 7.8 Checkpoint - Ensure all tests pass
  - Run every `skeleton/tests/test_report_*.py` file and the tests of the files touched.

- [x] 7.9 Call `tracked.write_sidecar` from the drill
  - One call of `tracked.sidecar_after_drill(record_path, plan.repo)` (which calls `tracked.write_sidecar` and prints an error on standard error) in `drillcmd.py`, right after `outfiles.write_record`, and the import of `tracked`; the drill goes on after an error (the record is valid without a sidecar). No other line of `drillcmd.py` changes.
  - _Requirements: 15.13_

- [x] 7.9a Admit only plain relative hardener diff paths
  - Superseded by 7.11: `privacyfile.privacy_of_harden` no longer reads a `diff_path` or a diff header at all. Regression: `test_report_sidecar_private.py`.
  - _Requirements: 15.13_

- [x] 7.10 Keep private words out of the public sidecar
  - In `tracked.py`, `spec_words` skips every chunk with `/`, `\`, a drive letter, `@` or a dot between atoms, drops the Login_Name atoms of the spec text and the home and temp path parts, and `write_public_sidecar` exits with code 2 (`TrackedError`) when a candidate identifier equals the current user name or any atom of it (privacyfile.current_user_names keeps the whole name, the name joined by _ and every atom split at hyphen, underscore, dot, space or any other non-alphanumeric character, atoms of any length, so it fails closed); `report/cli.py` adds the same names to the Login_Names of the Output_Scan. Tests plant hyphenated, spaced, dotted and underscored synthetic user names. Tests in `skeleton/tests/test_report_sidecar_site.py` plant a user name in a spec path and a host-like word, and patch the environment to a planted current user. The parser pin of `apps/line/exhibit-self/pin.json` reaches `site_privacy` as a digest.
  - _Requirements: 15.11, 15.12, 15.13, 15.16_

- [x] 7.11 Never mint an identifier or a tracked path from diff text
  - `tracked.identifiers_of` reads no patch; `privacyfile.privacy_of_harden` returns only the commit digests; `privacy_of_spot` reads `decoy_lines`, not `rabbit_lines`; `screen_diff`, `diff_names` and the header and absolute-path denylist are deleted. Tests: `test_tracked.py`, `test_report_privacy_headers.py` (every probe form on a patch, a hardener diff and spot rabbit lines), `test_report_privacy.py`, `test_report_golden.py`. The three committed sidecars are regenerated.
  - _Requirements: 15.13_

### 8. Site v2 (decision of 2 Dec, build of 3 Dec)

Group 8 implements Requirement 23 and Design "Site v2". Nothing in groups 1 to 7 is relaxed: the allowlist Redaction, the scan, the sidecars and `--check` keep their rules. The tasks run in order.

- [x] 8.1 Amend the spec first
  - Requirement 23, the design section "Site v2" and this group, before any code.
  - _Requirements: 23.1 to 23.19_

- [x] 8.2 `--spot-ref` and the fresh-clone proof
  - `--spot-ref <commit>` in `cli.py` (default: the `base_commit` of the spot record), validated as a full lower-case commit id and used by the blob reader. A test builds the spot input on a clone that lacks the setup commit of the record. CI checks out with `fetch-depth: 0`.
  - _Requirements: 23.11, 23.18_

- [x] 8.3 Control rounds
  - `controls.py` and `--controls <folder>`: the manifest, the diff, the check against the controls record and `evidence.json`.
  - _Requirements: 23.9_

- [x] 8.4 Exhibit roles, the plan and the rounds
  - `exhibit.py`, `rounds.py`, the fields of `SitePlan`, `--site-v2`.
  - _Requirements: 23.1, 23.2, 23.8_

- [x] 8.5 Script pages and the Repo anchor
  - `shell.py` (`SCRIPT_PAGES`, the v2 header and nav) and `scan.py` (scripts by page name, byte for byte; one Repo anchor per page).
  - _Requirements: 23.3, 23.4, 23.5_

- [x] 8.6 The v2 Stylesheet
  - `tokens2.py` and `layout2.py`: light only, the palette, type, spacing, stamps, dark code cards, the hero grid, the mobile order, reduced motion, token pairs as data.
  - _Requirements: 23.6, 23.19_

- [x] 8.7 The Play page
  - `play.py` and `playscript.py`: the hero, the four rounds, the details fallback, the result card, the recorded results and the three proof cards.
  - _Requirements: 23.7, 23.8, 23.10, 23.19_

- [x] 8.8 The Line and cachetools pages
  - `linepage.py` and `ctpage.py`.
  - _Requirements: 23.12, 23.14_

- [x] 8.9 The Guard page
  - `guardsite.py` in `apps/guarddrill/guarddrill/report/` and its use in `guarddrill.report`.
  - _Requirements: 23.13_

- [x] 8.10 The how page
  - `trail.py` and `howpage2.py`.
  - _Requirements: 23.15, 23.16_

- [x] 8.11 Build and CLI wiring, the rebuilt `docs/` and CI
  - `site2.py`, `cli.py`, the rebuild of `docs/` with the builder only (no `--base-url`), the `--check` step in `.github/workflows/ci.yml`, the privacy sidecars of the new records.
  - _Requirements: 23.1, 23.3, 23.16, 23.17, 23.18_

- [x] 8.12 Tests
  - `skeleton/tests/`: `test_report_site2_parts.py` (tokens, stamps, cards, the eligibility rule of the rounds, the script), `test_report_controls_round.py`, `test_report_spotref.py` (a clone without the setup commit), `test_report_site2_scan.py` (the Repo anchor and the scripts by page). `apps/guarddrill/tests/test_report_site2.py`: the whole v2 build from the committed records (pages, nav, relative links, removed pages, hero and result-card figures equal to the records, the guard pair, the committed `docs/`).
  - _Requirements: 23.1 to 23.19_

### 9. Site v3 (design of 3 Dec, build of 4 Dec)

Group 9 implements Requirement 24 and Design "Site v3". Nothing in groups 1 to 8 is relaxed: the allowlist Redaction, the scan, the sidecars and `--check` keep their rules. The tasks run in order.

- [x] 9.1 Amend the spec first
  - Requirement 24, the design section "Site v3" (with the components, motion and micro-copy rules, wireframes and the consistency pass) and this group, before any code.
  - _Requirements: 24.1 to 24.20_

- [x] 9.2 The v3 tokens and Stylesheet
  - `tokens2.py` (palette, type, space, radius, motion, `PAIRS`) and `layout2.py` (the whole v3 Stylesheet: header bar, skip link, footer, ruled grids, stamps in five tones, code cards, charts and fills, tables that stack, drawers, toggles, focus rings, reduced motion). No `/` or `\`, no colour outside the tokens.
  - _Requirements: 24.2, 24.3, 24.17, 24.18_

- [x] 9.3 The shared components and the shell
  - `ui.py` (stamp tones, code card with header, patch card, seconds and time ranges through the ledger, pin chip, metadata strip, KPI card, method box, chart rows and legend), `shell.py` (`SCRIPT_PAGES` with `line.html`, skip link, header bar, `<main id="main">`, footer) and `site2.py` (footer, scripts, bars).
  - _Requirements: 24.3, 24.4, 24.10, 24.14, 24.15, 24.19_

- [x] 9.4 The Play page
  - `play.py` and `playscript.py`: hero with the two links, game deck with the progress rail and the seed, kept choice, red false alarm, method strip, results ledger, spoiler table, proof cards.
  - _Requirements: 24.5, 24.6, 24.7_

- [x] 9.5 The Line page and the gate-vs-gate compare view
  - `linepage.py` and `LINE_SCRIPT`: dossier header, metadata strip, KPI deck, gate chart with time ranges and method box, the compare table and its pickers, false-alarm ledger, gap line, drawers with patch cards.
  - _Requirements: 24.8, 24.9, 24.10, 24.16_

- [x] 9.6 The cachetools page
  - `ctpage.py`: dossier header, metadata strip, KPI deck with time ranges, method box, per-change table with evidence links, heartbeat panel, gap line, drawers.
  - _Requirements: 24.12, 24.16_

- [x] 9.7 The Guard page
  - `guardsite.py`: dossier header and metadata strip from fixed tables, KPI deck, family chart, Crack the Hook toggles with Show all and Clear, pins of the two head commits.
  - _Requirements: 24.11, 24.16_

- [x] 9.8 The how page
  - `howpage2.py`: jump index, command box, placeholders list, method box, trail counter strip, proof table, pins with the guard head commits, records table with row anchors, versions, privacy, hashes.
  - _Requirements: 24.13, 24.15_

- [x] 9.9 Tests
  - `skeleton/tests/test_report_site3_parts.py` (token pairs, stamp tones, code and patch cards, seconds, pin chip, method box, escaping of record text through every component, the line script), `skeleton/tests/test_report_site3_scan.py` (the line page as a script page, no external request in any page or the Stylesheet), `apps/guarddrill/tests/test_report_site3.py` (the whole build: figures of every page equal the records, the compare table, chart widths, family table, anchors, footer, no record text in attributes). The v2 tests that pinned the v2 look follow the amended criteria.
  - _Requirements: 24.18, 24.19, 24.20_

- [x] 9.10 Rebuild `docs/`, check it and look at it
  - The CI `site` command without `--check` writes `docs/`; the `--check` form exits 0; headless Chrome screenshots of every page at 1440 and 390 px, and fixes for what looks wrong.
  - _Requirements: 24.1, 24.5, 24.18_

### 10. Site v4 (visual pass)

Group 10 implements Requirement 25 and Design "Site v4". The tasks run in order.

- [x] 10.1 Amend the spec first
  - Requirement 25, the design section and this group, committed before the build.
  - _Requirements: 25.1_

- [x] 10.2 Dark tokens, type scale and section rhythm
  - `tokens2.py` and `layout2.py`: dark values, the scale, 1200 px container, 128 px sections, `PAIRS` for every surface.
  - _Requirements: 25.1, 25.2, 25.3, 25.4_

- [x] 10.3 Markup: hero chip, number block, numbered cards, verdict tile rows, final band
  - `ui.py`, `play.py`, `linepage.py`, `ctpage.py`, `howpage2.py`, `site2.py` and `guardsite.py` only where the markup must change.
  - _Requirements: 25.5, 25.6, 25.7, 25.8, 25.9, 25.10_

- [x] 10.4 Tests
  - Contrast on every surface, custom properties defined and used, no external request, escape tile size, state word on every tile; the v3 tests that pinned old values follow.
  - _Requirements: 25.2, 25.12_

- [x] 10.5 Rebuild `docs/`, check it and look at it
  - The CI `site` command without `--check` writes `docs/`; `--check` exits 0; screenshots of every page at 1440, 390 and 320 px; fixes; retake.
  - _Requirements: 25.11_

### 11. Site v5 (cinematic hero)

Group 11 implements Requirement 26 and Design "Site v5". The tasks run in order.

- [x] 11.1 Amend the spec first
  - Requirement 26, the design section and this group, committed before the build.
  - _Requirements: 26.1_

- [x] 11.2 Hero markup and strip
  - `play.py` (and `ui.py` if needed): tagline with rule, visual from round 1, four-item strip; the Play card and bars below.
  - _Requirements: 26.2, 26.3, 26.4, 26.5, 26.6, 26.7_

- [x] 11.3 Hero styles
  - `layout2.py` and `tokens2.py`: full height, mask fade, glow, strip, breakpoints, motion budget, `PAIRS`.
  - _Requirements: 26.1, 26.8_

- [x] 11.4 Three wording fixes
  - `linepage.py` and `play.py`.
  - _Requirements: 26.9_

- [x] 11.5 Tests
  - The v4 tests that pinned old markup follow; new tests for 26.3, 26.6, 26.8, 26.9, 26.10.
  - _Requirements: 26.11_

- [x] 11.6 Rebuild `docs/`, check it and look at it
  - The CI `site` command without `--check` writes `docs/`; `--check` exits 0; screenshots at 1440, 390 and 320 px; fixes; retake.
  - _Requirements: 26.10_
### 12. Output_Scan rewrite

Group 12 implements Requirement 27 and Design "Output_Scan rewrite". The tasks run in order.

- [x] 12.1 Amend the spec first
  - Requirement 27, the design section and this group, committed before the rewrite.
  - _Requirements: 27.1, 27.2, 27.3, 27.4, 27.5, 27.6, 27.7, 27.8, 27.9, 27.10, 27.11, 27.12, 27.13, 27.14, 27.15_

- [x] 12.2 Rewrite `scan.py` in place
  - The same public names and the same findings, written afresh from the clauses and the frozen tests. No test, fixture or record changes.
  - _Requirements: 27.1, 27.2, 27.3, 27.4, 27.5, 27.6, 27.7, 27.8, 27.9, 27.10, 27.11, 27.12, 27.13, 27.14, 27.15_

- [ ] 12.3 Run the frozen tests and the check
  - Every test file that imports the scan or a caller passes as before; `--check` exits 0.
  - _Requirements: 27.1, 27.15_

- [x] 12.4 Review fix round 1: amend the spec first
  - Qualify 27.1 (ambient inputs) and 27.5 (a `scripts` entry for `spot.html`); 27.8 bogus declarations and marked sections; 27.10 the CSP exemption only for the real element and the Page's own script source; 27.12 the lower-case length; 27.15 the eight trunk names and `_json_strings(value=...)`; design D-scan-4 to D-scan-6.
  - _Requirements: 27.1, 27.5, 27.8, 27.10, 27.12, 27.15_

- [x] 12.5 Review fix round 1: rewrite in its own structure, fix and test
  - `scan.py` written again so that no normalised body or run of four statements matches trunk; tests first in `skeleton/tests/test_report_scan_fixes.py` (each fails on `15e9fcd`); the frozen tests give the same results as trunk on Windows and in WSL; the differential check finds differences only where 27.8, 27.10 and 27.12 make the scan stricter.
  - _Requirements: 27.1, 27.5, 27.8, 27.10, 27.12, 27.15_
- [x] 12.6 Review fix round 2: amend the spec first
  - Requirement 27.5 (an unencodable script is ignored) and 27.10 (the joined view of a `meta content` is asked the privacy questions); design D-scan-4.
  - _Requirements: 27.5, 27.10_
- [x] 12.7 Review fix round 2: tests first, then the fixes
  - `skeleton/tests/test_report_scan_fixes2.py` (each test fails on `9153e7b`): a login or credit figure split by a quoted `sha256` text, and a page scripted with an unencodable string; the declaration callbacks record their finding in their own structure.
  - _Requirements: 27.5, 27.10_
- [x] 12.8 Review fix round 3: amend the spec first
  - Requirement 27.5 (overrides replace the default before unencodable scripts are discarded) and design D-scan-4 (the quoted-digest cleanup is linear).
  - _Requirements: 27.5, 27.10_
- [x] 12.9 Review fix round 3: tests first, then the fixes
  - `skeleton/tests/test_report_scan_fixes3.py` (each test fails on `f17cf9a`): the built-in spot script does not stay exempt under an unencodable override; many quoted digests scan in linear time.
  - _Requirements: 27.5, 27.10_

### 13. Public sources for the Redaction

Group 13 implements Requirement 15.11 (Public_Source_Atoms) and Design "Public sources". The tasks run in order.

- [x] 13.1 Amend the spec first
  - Requirement 15.11 (the Public_Source_Atom term, the sources, the refusals that stay), the sidecar clause on byte-identical output, and the design section, committed with the tests.
  - _Requirements: 15.11_

- [x] 13.2 Tests first
  - `skeleton/tests/test_report_publicsrc.py`: the committed `index`, `line`, `how` and `cachetools` pages hold no `<redacted>` for the words of the examples of the site test (each fails on `0fb60a8`), and the privacy fixture (a fake login name, a home path, an email, a token and a credit figure in a fixture spec) stays refused. `test_redactioncheck_vocabulary.py` reads the recorded vocabulary fixture of `11a88d7`.
  - _Requirements: 15.11, 15.14_

- [x] 13.3 Add `publicsrc.py` and wire it
  - `Privacy.public_atoms`, `allowed`, `cli` and the how page note; `scan.py` unchanged.
  - _Requirements: 15.11_

- [x] 13.4 Rebuild `docs/` and check it
  - The CI `site` command without `--check` writes `docs/`; `--check` exits 0 with no publication violation; the remaining `<redacted>` of the pages are the sentences that explain the rule.
  - _Requirements: 15.11, 26.10_

### 14. Site v6, the security look and three polish fixes

Group 14 implements Requirement 28 and Design "Site v6". The tasks run in order.

- [x] 14.1 Amend the spec first
  - Requirement 28, the design section and this group.
  - _Requirements: 28.1, 28.2, 28.3, 28.4, 28.5, 28.6, 28.7, 28.8, 28.9, 28.10_
- [x] 14.2 Restyle and fix
  - Tokens, Stylesheet, header pill, hero strip and headline split, primary and secondary pills, dossier rhythm (issue 5), wrapping navigation (issue 4), wrapping commands (issue 6), the unified diff of the live drill (issue 3); the tests that pin the old panel colours follow.
  - _Requirements: 28.1, 28.2, 28.3, 28.4, 28.5, 28.6, 28.7, 28.8, 28.9_
- [ ] 14.3 Rebuild `docs/` and check it
  - The CI `site` command writes `docs/`; `--check` exits 0 with no publication violation; the report test files give no new failure against trunk on Windows and in WSL.
  - _Requirements: 28.10_

## Notes

- Every task is required. Required property tests: Properties 1 to 13, in tasks 1.5, 2.6, 2.7, 3.3, 3.4, 3.6, 3.7, 4.5, 5.1, 5.2, 5.3, 5.4 and 5.5. The review fix of groups 1 and 2 adds Property 14 (the rebuild command) in `skeleton/tests/test_report_build.py`, and a Property 1 test over criterion texts in `skeleton/tests/test_report_cells.py`.
- Each task lists the requirement ids it covers. A task claims only criteria that it implements or verifies. Property tasks carry their property number and a Validates line.
- Checkpoints close groups 1 to 5 and the plan ends with the final checkpoint 6.2 and the Driver task 6.3.
- The hardener and planter lanes may not be merged when this plan runs. The site reads `not_tested` and `note` with `getattr`, reads harden records with its own reader, and imports nothing from `redrabbit.hardener` or `redrabbit.planter`. Tests that need those modules skip with the reason `hardener not merged` or `planter not merged`, and turn on by themselves.
- `python -m redrabbit report` is not built by this plan (design D1). Task 5.9 holds the test that turns on when the owner adds the join step.
- The visual pass of Sat 28 edits `tokens.py` and `layout.py` and the goldens that follow from them. Nothing else in this plan changes.
- No task edits a file of the Off_Limits list, and no task enables GitHub Pages.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.6"] },
    { "id": 1, "tasks": ["1.3", "1.5"] },
    { "id": 2, "tasks": ["1.4"] },
    { "id": 3, "tasks": ["1.7"] },
    { "id": 4, "tasks": ["2.1", "2.3"] },
    { "id": 5, "tasks": ["2.2", "2.7"] },
    { "id": 6, "tasks": ["2.4"] },
    { "id": 7, "tasks": ["2.5", "2.6"] },
    { "id": 8, "tasks": ["2.8"] },
    { "id": 9, "tasks": ["3.1", "3.5", "4.1"] },
    { "id": 10, "tasks": ["3.2", "3.4", "3.6", "3.7", "4.2"] },
    { "id": 11, "tasks": ["3.3", "4.3"] },
    { "id": 12, "tasks": ["3.8", "4.4", "4.5"] },
    { "id": 13, "tasks": ["4.6"] },
    { "id": 14, "tasks": ["5.1", "5.2", "5.3", "5.4", "5.5", "5.6", "5.7", "5.8", "5.9"] },
    { "id": 15, "tasks": ["5.10"] },
    { "id": 16, "tasks": ["6.1"] },
    { "id": 17, "tasks": ["6.2"] },
    { "id": 18, "tasks": ["6.3"] },
    { "id": 19, "tasks": ["8.1"] },
    { "id": 20, "tasks": ["8.2", "8.3"] },
    { "id": 21, "tasks": ["8.4", "8.5", "8.6"] },
    { "id": 22, "tasks": ["8.7", "8.8", "8.9", "8.10"] },
    { "id": 23, "tasks": ["8.11"] },
    { "id": 24, "tasks": ["8.12"] },
    { "id": 25, "tasks": ["9.1"] },
    { "id": 26, "tasks": ["9.2", "9.3"] },
    { "id": 27, "tasks": ["9.4", "9.5", "9.6", "9.7", "9.8"] },
    { "id": 28, "tasks": ["9.9"] },
    { "id": 29, "tasks": ["9.10"] },
    { "id": 30, "tasks": ["11.1"] },
    { "id": 31, "tasks": ["11.2", "11.4"] },
    { "id": 32, "tasks": ["11.3"] },
    { "id": 33, "tasks": ["11.5"] },
    { "id": 34, "tasks": ["11.6"] },
    { "id": 35, "tasks": ["12.1"] },
    { "id": 36, "tasks": ["12.2"] },
    { "id": 37, "tasks": ["12.3"] },
    { "id": 38, "tasks": ["12.4"] },
    { "id": 39, "tasks": ["12.5"] },
    { "id": 40, "tasks": ["12.6"] },
    { "id": 41, "tasks": ["12.7"] },
    { "id": 42, "tasks": ["12.8"] },
    { "id": 43, "tasks": ["12.9"] },
    { "id": 44, "tasks": ["13.1"] },
    { "id": 45, "tasks": ["13.2"] },
    { "id": 46, "tasks": ["13.3"] },
    { "id": 47, "tasks": ["13.4"] },
    { "id": 48, "tasks": ["14.1"] },
    { "id": 49, "tasks": ["14.2"] },
    { "id": 50, "tasks": ["14.3"] }
  ]
}
```
