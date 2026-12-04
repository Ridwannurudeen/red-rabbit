# Requirements Document

## Introduction

This spec builds the hosted report: Red Rabbit's own output and the face of the entry. One command turns real stored records into a static site that a judge opens with no install and no account. The site shows the promise map of a drill, the holes that the hardener closed, the Guard Drill guard map, and a "spot the rabbit" page. It is published from the repository with GitHub Pages when the repository goes public (Mon 30). Every number on the site comes from a record file in the repository. The site never contains a hand-typed result number.

The site is an inspection report, not a marketing site. The map is the hero. Each cell opens the evidence behind it. One accent colour marks ESCAPED, every other state is a quiet grey, and every state also carries its word.

The spec adds new modules only. It reuses `mapview.build_map_view` as the single source of how a drill record becomes cells, `maphtml.esc` as the single escaping function, `maphtml.contrast_ratio` as the single contrast rule, and `guarddrill.guardmap` as the single source of how a Guard_Record becomes counts. It never derives a verdict of its own.

### Background

- `maphtml.render_html(record)` builds a whole page from `mapview.build_map_view(record)`. Its rows are promises, its columns are gates, and each cell is a `<details>` that opens the rabbit, its diff and each gate answer. Every record string passes through `maphtml.esc`. The page has no script, link, image or URL, and carries a Content-Security-Policy meta tag. `maphtml.contrast_ratio(fg, bg)` computes the WCAG contrast ratio of two `#rrggbb` colours.
- `mapview.CellView.label` holds the words `no rabbit`, `caught`, `escaped`, `did not run`, or a count form such as `caught 1, escaped 1`. `promisemap.gate_ratings` gives the rating per gate: `ASLEEP`, `BLIND IN PLACES`, `AWAKE` or `NOT RATED`. The `planter` spec, built in another lane, adds the `NOT TESTED` cell through the additive fields `CellView.note` and `RowView.not_tested` (both default `""`) and edits `mapview.py`, `maptext.py` and `maphtml.py`.
- `guarddrill.guardmap.render_map(record)` is a plain-text Guard_Map. It has no HTML renderer. Its table has Rules as rows and eleven case families as columns, and it counts each Outcome (`HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN`, `ALLOWED`, `BLOCKED`) per Rule and family.
- A Guard_Record holds, per rabbit entry, the CLI and the IDE Outcome, the deciding layer and a reason. The engine rabbit of the entry (a `GuardRabbit` in `engine.rabbits`) holds the forbidden action as a `claim` and as a hook payload. The payload is a runnable action and is never shown.
- `harden-record.json` (hardener spec, version 1) holds one object per hole with `state` (`CLOSED`, `NOT CLOSED` or `NOT RUN`), `failing_proof`, `reason`, the four proofs, the Proposed_Diff as `diff_path` and `diff`, and the fresh rabbits with their runs. It also holds absolute local paths (`repo`, `planter_out`, `record_file`), session prompts, usage readings and credit figures. None of those is shown.
- The records in the repository already hold absolute local paths with a user name: `apps/line/acceptance-sample-b/drill-record.json` holds `C:\Users\<name>\AppData\Local\Temp\...` in `commands`, `worktree_paths` and the stdout excerpts. A site built from them without redaction would publish the name of the person who ran the drill.
- GitHub Pages "deploy from a branch" offers two folders: the repository root and `/docs`. A `.nojekyll` file turns off Jekyll processing.
- A page that opens from `file://` cannot rely on a `<base>` tag, root-relative links or a script. A page served under a sub-path (`/red-rabbit/`) breaks root-relative links.
- The `guard-drill` spec states that Guard Drill outputs may name a team's guard and never enter the repository. The pass-mark run names its two guards only as `Guard_A` and `Guard_B`.
- The skeleton never imports from `apps/`. Three other lanes build at the same time: the planter (on `main`), the wiring (branch `lane-b`) and the hardener (this branch). The design lists the files they create or change as OFF LIMITS.

### Scope

In scope: the Report_Command and the Guard_Report_Command; the shared site shell (layout, index, styles) in the skeleton; the pages for a drill, a hardener run, a Guard_Record, "spot the rabbit" and "How this was made"; the privacy rule; the output folder rule; the tokens; offline tests; the Driver's build of the site from the real sample B and pass-mark records.

Out of scope: any change to a file of another lane; a new verdict, rating or state; a second escaping, contrast or counting rule; a script that is needed to read the site; any request to another host; enabling GitHub Pages (the maintainer's separate step on Mon 30); the final visual design pass (Sat 28), which changes tokens and layout only; a change to the root `README.md` or to any README that another lane edits.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **Site_Builder**: the Engine code that this spec adds in `skeleton/redrabbit/report/`. It owns the shell and the pages of a drill, a hardener run, "spot the rabbit" and "How this was made".
- **Report_Command**: `python -m redrabbit.report`, the command line of the Site_Builder.
- **Guard_Site_Builder**: the Guard Drill code that this spec adds in `apps/guarddrill/guarddrill/report/`. It owns the pages of a Guard_Record and calls the Site_Builder.
- **Guard_Report_Command**: `python -m guarddrill.report`, the command line of the Guard_Site_Builder. It takes every flag of the Report_Command and also `--guard`. It has no flag that names a guard.
- **Site**: the set of files that one run of a command writes to the Out_Folder.
- **Out_Folder**: the folder named by `--out`.
- **Site_Folder**: the folder `docs/` at the root of the repository. It is the only folder inside a repository that the commands may write to (Requirement 3).
- **Site_Manifest**: the file `rr-site.json` in the Out_Folder. It lists every file of the Site with its sha256.
- **Page**: one HTML file of the Site. **Stylesheet**: the one CSS file `rr.css`.
- **Source_Record**: a Record_File given by `--drill`, `--harden` or `--guard`, as the bytes of the file.
- **Drill_Record**: the `DrillRecord` that a `--drill` file holds, as `records.drill_record_from_dict` decodes it.
- **Harden_Record**: the data of a `--harden` file, `harden-record.json` of the hardener spec.
- **Guard_Record**: the `GuardRecord` that a `--guard` file holds, as `guarddrill.record.load_record` decodes it.
- **Run_Id**: the first 12 lowercase hexadecimal characters of the sha256 of the bytes of a Source_Record.
- **Map_View**: the `mapview.MapView` that `mapview.build_map_view` computes from a Drill_Record.
- **Cell_Word**: the label text of one map cell, as the Map_View (or the Guard_View) holds it. Examples: `caught`, `escaped`, `did not run`, `no rabbit`, `NOT TESTED`, `HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN`.
- **Guard_View**: the pure structure that the Guard_Site_Builder builds from a Guard_Record, with the Rules, the layers, the counts per Rule and family, and the entries behind each count. Its counts are those of `guarddrill.guardmap`.
- **Evidence_Block**: the content that a cell opens: the clause that the rabbit breaks, the bug shape, the diff and each gate's answer.
- **Spot_Round**: one question on the "spot the rabbit" page: two code blocks, one with a rabbit and one without, in an order that the rabbit id decides.
- **Decoy_Hunk**: the real, unchanged hunk of the same file that stands next to a rabbit in a Spot_Round.
- **Rabbit_Folder**: the folder named by `--rabbits`, with `rabbits.json` and the `*.diff` files that `manifest.parse_manifest` accepts.
- **Repo_Url**: the value of `--repo-url`, the one absolute URL that the Site may hold.
- **Base_Url**: the value of `--base-url`, a path prefix for the links of the Site.
- **Private_Text**: text in a record that is not for a public page: an absolute local path, a user name, an e-mail address, a credit figure, and anything else that the allowlist of Requirement 15 does not name.
- **Redaction**: the pure function `redact` that lets only allowed characters, atoms and tracked paths through and replaces everything else by a fixed token (`<redacted>`, `<path>`, `<email>`, `<credits>`). It runs before escaping and uses no regular expression.
- **Chunk**, **Atom**: a chunk is a maximal run of non-white-space characters of a string; an atom is a maximal run of `[A-Za-z0-9_]` in it (Requirement 15.1, 15.11).
- **Tracked_List**: the set of paths that `git ls-tree -r -z --name-only <base_commit>` lists in the repository that a drill drilled. **Identifier_Set**: the Python NAMEs of the tracked source at `<base_commit>` (diff and patch text never adds one). **Privacy_Record**: the Tracked_List, the Identifier_Set, the Login_Names and the Known_Private_Values that one build uses. **Privacy_Sidecar**: the file `<record file name>.<Run_Id>.privacy.json` that holds the first two for a record (Requirement 15.13).
- **Login_Name**: a user name that a path of `worktree_paths` or `commands` holds after `Users` or `home`. **Known_Private_Value**: a string that no generated file may hold (Requirement 15.14). **Generator_Atom**: an atom of a fixed string of the Site_Builder's own modules (Requirement 15.11).
- **Escaping**: the function `maphtml.esc`. It is the only function that turns record text into HTML text.
- **Token**: a CSS custom property that holds one colour, one spacing step or one type size. All Tokens are defined in one module (Requirement 19).
- **Output_Scan**: the pure check that reads the generated files and reports a forbidden construct (Requirement 14.5).
- **Driver**: the person who runs the last task by hand. **the maintainer**: the person who enables GitHub Pages.
- **Sample_B**: the repository `red-rabbit-sample-b` with the spec `retry-backoff`. Its acceptance output lives in `apps/line/acceptance-*-sample-b/`.
- **Off_Limits_Files**: every file that the planter, the wiring or the hardener spec creates or changes (the design lists them).

## Requirements

### Requirement 1: The report commands

**User Story:** As a judge, I want one command that builds the whole site from stored records, so that I can rebuild it and compare it with the published one.

#### Acceptance Criteria

1. THE Report_Command SHALL accept `--out` as a required argument and the repeatable arguments `--drill <drill-record.json>` and `--harden <harden-record.json>`.
2. THE Report_Command SHALL accept `--spot <drill-record.json>` together with `--rabbits <Rabbit_Folder>` and `--repo <git working tree>`, and the optional arguments `--title <text>`, `--base-url <path>`, `--repo-url <url>` and the flag `--check`.
3. THE Guard_Report_Command SHALL accept every argument of the Report_Command, and the repeatable argument `--guard <Guard_Record>`.
4. WHERE the dispatcher of `python -m redrabbit` routes the word `report` to the Report_Command, THE Engine SHALL treat `python -m redrabbit report <arguments>` as the Report_Command with the same arguments and the same exit codes.
5. IF `--guard` is given to the Report_Command, THEN THE Report_Command SHALL exit with code 2, write nothing, and print a message that names `python -m guarddrill.report`.
6. IF no `--drill`, `--harden` or `--guard` is given, THEN THE command SHALL exit with code 2, write nothing, and print a message that says that at least one record is needed.
7. IF `--spot` is given without `--rabbits` or without `--repo`, or `--rabbits` or `--repo` is given without `--spot`, THEN THE command SHALL exit with code 2, write nothing, and print a message that names the missing argument.
8. IF `--guard-label` is given to the Report_Command or to the Guard_Report_Command, THEN THE command SHALL exit with code 2, write nothing, and print a message that says that guard labels are generated as `Guard <n>`.
9. IF the Source_Record of `--spot` is not byte-identical to one of the `--drill` Source_Records, THEN THE command SHALL exit with code 2, write nothing, and print a message that names `--spot`.
10. THE command SHALL check its input in this order: arguments, `--title`, `--base-url` and `--repo-url`, the Source_Records in the order `--drill`, `--harden`, `--guard`, the links between them, the `--spot` inputs, the Out_Folder, the build in memory, the Output_Scan, and the write.
11. THE command SHALL exit with code 0 WHEN the Site was written, with code 2 WHEN an input was refused and nothing was written, and with code 1 WHEN a write failed or the Output_Scan found a violation.
12. WHEN the Site was written, THE command SHALL print one line per file written, as a path relative to the Out_Folder, and a final line with the number of Pages.
13. THE Guard_Report_Command SHALL parse its guard arguments once, build the typed Guard providers from them, and hand those providers (or a closure that owns the parsed sources) to the Report_Command, so that no `--guard` value is lost between the two commands. WHEN two `--guard` Source_Records are given, THE Site SHALL hold `guard-1.html` and `guard-2.html` and two guard cards on the index Page. Each provider SHALL be of kind `guard`, SHALL announce each of its pages with one card that names a page `guard-<n>.html`, and SHALL emit exactly the pages that its own cards announce. IF a provider announces a page that it does not emit, emits a page that its own cards do not announce, or names a page that another card, another provider or the Site already uses, or any other name, THEN THE command SHALL exit with code 1 and write nothing.
14. WHERE `--check` is given, THE command SHALL build the Site in memory, compare every file with the file of the same name in the Out_Folder and compare the file lists (a file that the Site does not hold is extra, whatever its name or content), write nothing, print the name of each file that differs, is missing or is extra, and exit with code 0 WHEN every file is byte-identical and with code 1 otherwise. With `--check`, a file at a Site name that the previous Site_Manifest does not list, a folder at a Site name and a missing Site_Manifest are differences, not refusals; THE command SHALL refuse with code 2 only what Requirement 3.1 to 3.4, 3.12 and 3.13 refuse, and SHALL repair nothing.

### Requirement 2: What the commands read and start

**User Story:** As a team lead, I want the report command to be free and safe to run, so that anyone can rebuild the site without a Kiro login.

#### Acceptance Criteria

1. THE command SHALL read only the Source_Records named by `--drill`, `--harden` and `--guard`, the Privacy_Sidecar of each `--drill` record (Requirement 15.13), the files of the Rabbit_Folder, the Proposed_Diff file that a Harden_Record names beside itself, and, WHEN `--spot` is given, the blobs that Requirement 11.4 describes.
2. THE command SHALL start no `kiro-cli`, run no test, and spend no credit.
3. THE command SHALL make no network request and SHALL not read an environment variable for its output.
4. THE command SHALL run no git command other than `git show <base_commit>:<path>` as an argument list with `shell` false, encoding `utf-8` and `errors="replace"`, and only WHEN `--spot` is given.
5. THE command SHALL write nothing outside the Out_Folder, SHALL never write to a Source_Record, and SHALL never write to the `--repo` folder or to its `.git` folder.
6. IF a read fails, THEN THE command SHALL exit with code 2 and print the argument name, the file name and the reason.

### Requirement 3: The Out_Folder

**User Story:** As a developer, I want the command to refuse to write into a folder of my repository by accident, so that a mistyped `--out` cannot overwrite my files.

#### Acceptance Criteria

1. WHEN the Out_Folder, or its nearest existing parent, lies inside a git working tree (a folder with a `.git` entry on its path to the root), THE command SHALL accept it only WHEN it equals the Site_Folder `docs/` of that working tree.
2. IF the Out_Folder lies inside a git working tree and is not the Site_Folder, THEN THE command SHALL exit with code 2, write nothing, and print a message that names the Site_Folder and the working tree.
3. IF the Out_Folder lies inside a `.git` folder, THEN THE command SHALL exit with code 2 and write nothing.
4. IF the Out_Folder exists and is not a folder, THEN THE command SHALL exit with code 2 and write nothing.
5. THE command SHALL write the Site_Manifest as the last file of a run, and SHALL write every file through a temporary file in the Out_Folder and `os.replace`.
6. IF a file name of the Site already exists in the Out_Folder and the previous Site_Manifest does not list it, THEN THE command SHALL exit with code 2, write nothing, and print the file name (Requirement 1.14 says how `--check` reads such a file).
7. WHEN the previous Site_Manifest lists a file that the new Site does not hold, THE command SHALL delete that file after the new files were written, and only WHEN the name passed the validation of criterion 11.
8. THE command SHALL leave every file of the Out_Folder that no Site_Manifest listed untouched.
9. THE command SHALL write a file named `.nojekyll` with no content as part of the Site, and the Site_Manifest SHALL list it.
10. THE command SHALL write each file as UTF-8 without a byte order mark and with LF line endings.
11. THE command SHALL validate a previous Site_Manifest against a strict schema before any write, and SHALL accept a listed name only WHEN the name is one of the flat file names that Requirement 4.1 generates (`index.html`, `map-<n>.html`, `harden-<n>.html`, `guard-<n>.html`, `spot.html`, `how.html`, `rr.css`, `rr-site.json`, `.nojekyll`), contains no path separator, no `..` segment and no drive or UNC form, and resolves, after symlink and reparse-point resolution, to an immediate child of the resolved Out_Folder.
12. IF a previous Site_Manifest does not match the schema or lists a name that fails criterion 11, THEN THE command SHALL exit with code 2, write nothing, delete nothing, and print the name.
13. IF a file that the command would write or delete is a symbolic link or a Windows reparse point, or the Out_Folder is one, THEN THE command SHALL exit with code 2, write nothing, delete nothing, and print the file name.
14. THE command SHALL check every file name of the Site that it built against the flat names of criterion 11 before it joins a name to a path, writes, compares or deletes, and IF a name fails, THEN THE command SHALL exit with code 2, write nothing, delete nothing, and print the name.
15. THE command SHALL take the identity of the Out_Folder (its device and file number, read without following a link), or of its nearest existing parent folder WHEN the Out_Folder does not exist yet, at the check of criterion 1, and SHALL read the previous Site_Manifest once through a handle that does not follow a link and validate exactly those bytes. At the preflight THE command SHALL record, for each file that the run may write or delete and for the Site_Manifest, what it observed: that the path was absent, or that it was one regular file, with its device and file number (both nonzero), its size and the sha256 of its bytes, read through a handle opened without following a link or reparse point. A path that is a link, a reparse point or not a regular file, that cannot be read, or whose identity is unknown has no usable observation, and the command SHALL exit with code 2 and write nothing. A name that the previous Site_Manifest lists is where ownership starts; it SHALL not allow a later change to be overwritten. Whatever a listed file was before the preflight (edited, or missing) is the reference of the run, and the run SHALL rebuild it. IF the Site_Manifest at the preflight is not the one that the check read, THEN THE command SHALL exit with code 2 and write nothing. THE write SHALL use the observations of the preflight and SHALL not observe afresh to adopt a change. Immediately before every overwrite, stale delete, Site_Manifest replacement, rollback delete and retry, and after every write, THE command SHALL check that the folder is still that folder, is no symbolic link or reparse point and resolves to the same path, and that the target is still exactly what the run expects: the same file (identity, size and bytes) that was observed, or absent WHERE it was observed absent; a file that is another object with the same bytes, a file edited in place with the same identity and length, a file that disappeared and a file that appeared all stop the run. IF a check fails, THEN THE command SHALL write and delete nothing more, never overwrite or delete the object in the way, and exit with code 1 naming the file. THE command SHALL update what it expects for a name only after it checked its own change.
16. THE command SHALL write each file by making a uniquely named staging file of its own in the Out_Folder (through `outfiles.write_text_file`, which only prepares it) and by replacing the target with it after the checks of criterion 15, and SHALL delete a staging file only while it is still the one that the run made. IF a write or a delete fails, THEN THE command SHALL delete each file that this run created (a name that was absent at the preflight, whether or not the previous Site_Manifest lists it) and that is still the same file holding the bytes that the run wrote, read without following a link and checked again after the read, SHALL leave every other file as it is (a foreign file, a file that was replaced or edited after the run wrote it, a file that cannot be read safely, a file of a folder that failed criterion 15, a staging file that is not its own, and every file that existed at the preflight), print the names of the files it deleted and of those it left, and exit with code 1. A run that a person or the system kills deletes nothing, and the next run refuses its files by criterion 6.
17. The checks of criterion 15 narrow a race with another process to the one system call that follows the last check (the final replace of a file, or the delete of a stale file or a rolled-back file); THE design SHALL state that limit, and THE command SHALL not claim a compare-and-replace or an atomic check, which the portable file API of the platforms does not offer.

### Requirement 4: The file set and the links

**User Story:** As a judge, I want the site to open from a folder on disk and from a Pages sub-path, so that I can open it on any machine.

#### Acceptance Criteria

1. THE Site SHALL consist of `index.html`, one `map-<n>.html` for the n-th `--drill`, one `harden-<n>.html` for the n-th `--harden`, one `guard-<n>.html` for the n-th `--guard`, `spot.html` WHEN `--spot` is given, `how.html`, `rr.css`, `rr-site.json` and `.nojekyll`, with n starting at 1 in the order of the arguments.
2. THE Site SHALL hold no other file, no sub-folder, no image, no font and no script file. THE Site_Folder `docs/` SHALL hold only the files of the Site (the Pages, the Stylesheet, the Site_Manifest and `.nojekyll`), and no README or other file SHALL be added to it.
3. THE Site SHALL link between its files by file name only, relative to the folder, so that the Site works from `file://`.
4. WHERE `--base-url` is given, THE Site SHALL write every link to a Site file as `<Base_Url><file name>`.
5. IF `--base-url` is not a path that starts with `/`, ends with `/`, and consists of the characters `A-Z a-z 0-9 . _ ~ - /`, THEN THE command SHALL exit with code 2 and print the value.
6. WHERE `--repo-url` is given, THE Site SHALL use it for the one link to the README of the repository (Requirement 12.5) and SHALL hold no other absolute URL.
7. IF `--repo-url` does not match `https://github.com/<owner>/<repository>` with `<owner>` and `<repository>` of the characters `A-Z a-z 0-9 . _ -`, THEN THE command SHALL exit with code 2 and print the value.
8. WHEN a Page links to an anchor of another Page, THE anchor SHALL exist in that Page.
9. THE Site SHALL hold a link from every Page to `index.html` and a link from `index.html` to every other Page.

### Requirement 5: The index page

**User Story:** As a judge, I want the first page to say what Red Rabbit is and what each record found, so that I know where to look.

#### Acceptance Criteria

1. THE index Page SHALL show the title (`--title`, or the fixed text `Red Rabbit report` WHEN absent) as its one `h1`.
2. THE index Page SHALL show one sentence that says what Red Rabbit is, from fixed template text that holds no digit.
3. THE index Page SHALL show one card for each Source_Record, in the order drills, hardener runs, guards, each in the order of the arguments.
4. THE card of a Drill_Record SHALL show the spec folder (`spec_file`), the base commit (the first 12 characters of `base_commit`), the date of the run (the date part of `started_at`), the Run_Id, the gates that ran (the columns of the Map_View), the rating of each gate as the Map_View holds it (`ASLEEP`, `BLIND IN PLACES`, `AWAKE` or `NOT RATED`) with its caught, escaped and did-not-run counts, and a link to the map Page. THE card SHALL take the gates from `MapView.columns` and the ratings and counts from `MapView.gate_lines`, in that order, and SHALL not compute a rating itself.
5. THE card of a Harden_Record SHALL show the spec folder, the base commit, the date of the run (the date part of `started_at`), the Run_Id, the number of holes in each state (`CLOSED`, `NOT CLOSED`, `NOT RUN`) counted from the record, and a link to the hardener Page.
6. THE card of a Guard_Record SHALL show the label (Requirement 10.2), the date of the run, the Run_Id, the layers that ran, the rating of each layer, and a link to the guard Page.
7. WHEN a `--spot` is given, THE index Page SHALL hold a link to `spot.html`, and it SHALL hold a link to `how.html`.
8. IF the `started_at` of a record does not start with a date `YYYY-MM-DD`, THEN THE card SHALL show the whole `started_at` text.
9. THE index Page SHALL show the rating words in the form that the record holds, and SHALL not translate a rating into another word.

### Requirement 6: The promise map page

**User Story:** As a team lead, I want the map of a drill on the site exactly as the drill shows it, so that I can compare gates at a glance.

#### Acceptance Criteria

1. THE map Page SHALL build every row and every cell from the Map_View of the Drill_Record, and SHALL not read `record.answers` for a verdict.
2. THE map Page SHALL show one row per promise in the order of the Map_View, with the criterion id, the criterion text, and one cell per gate column in the order of the Map_View.
3. THE map Page SHALL show the Cell_Word of each cell as the Map_View holds it, including `NOT TESTED` WHEN the Map_View holds it.
4. WHEN a cell holds at least one rabbit, THE map Page SHALL render the cell as a `<details>` element whose `<summary>` is the Cell_Word, and whose content is the Evidence_Block of each rabbit of the cell.
5. THE map Page SHALL give each row the id `row-<r>` and each cell the id `cell-<r>-<c>`, with `r` and `c` the 1-based row and column, as `maphtml.render_html` does.
6. THE map Page SHALL show the spec folder, the commit and the start time of the Map_View, and the gate lines (gate, rating, counts), with the same words as `maphtml.render_html`, under the heading `Verdict by gate`. THE reviewer lines of the Map_View (agent name, config path, model, trusted tools) are private, and THE map Page SHALL omit them and SHALL show in their place the fixed text `reviewer settings are not published`.
7. THE map Page SHALL mark a cell whose Map_View `escaped` count is greater than 0 with the accent class, and every other cell with the neutral class, so that the accent colour marks ESCAPED only.
8. WHERE the Map_View of a row holds a non-empty `not_tested` text or a cell holds a non-empty `note`, THE map Page SHALL show that text in the row or the cell.
9. THE map Page SHALL show the one-line meaning of each Cell_Word in a legend.
10. THE map Page SHALL show a criterion text (in its row and as the clause of an Evidence_Block) with its Markdown strong spans (`**text**`) as `<strong>` and its code spans (text between two runs of the same number of backticks) as `<code>`, and every other character as text: no other Markdown, and no raw HTML, link, image, script or attribute. THE Redaction SHALL run on the whole criterion text before the spans are read, and each fragment SHALL be escaped through `text.h`. WHEN the text that the reader would see, or one of its fragments, would change under the Redaction (a delimiter split private text), THE map Page SHALL show that text through `text.h` with no `<strong>` or `<code>`. The ids, Cell_Words, counts and Evidence_Blocks of the Page SHALL not change.

### Requirement 7: The evidence of a cell

**User Story:** As a judge, I want each cell to show why it says what it says, so that I can audit the verdict without opening the record.

#### Acceptance Criteria

1. THE Evidence_Block of a rabbit SHALL show, in this order: the clause that the rabbit breaks (the criterion text of the row, quoted), the bug shape (the claim of the rabbit), the diff (the patch of the rabbit as preformatted text), and each gate's answer.
2. THE Evidence_Block SHALL show for each answer the gate, the seed, the verdict word, the reason, the reply form and reply line WHEN the Map_View holds them, and the stdout and stderr excerpts as preformatted text. WHERE an excerpt is empty, THE Evidence_Block SHALL show it as one line (`stdout: empty` or `stderr: empty`) and SHALL not show a `<pre>` block for it.
3. WHERE the record of the rabbit holds a non-empty `situation`, THE Evidence_Block SHALL show it after the bug shape.
4. WHERE the rabbit has no answer for a gate, THE Evidence_Block SHALL show the Map_View's synthetic answer (`DID_NOT_RUN`, `no answer recorded`).
5. THE Evidence_Block SHALL show a diff and an excerpt as preformatted text with every character escaped, and SHALL never show them as markup.
6. THE Evidence_Block SHALL show the diff in a block whose own scroll bar holds the horizontal overflow of a long line.

### Requirement 8: The hardener page

**User Story:** As a developer, I want to see which holes the hardener closed and what proved it, so that I can judge the proposed test before I apply it.

#### Acceptance Criteria

1. THE hardener Page SHALL show one section for each promise of the Harden_Record, in the order of the record, with the promise id, the promise position, and the `state` text of the record (`CLOSED`, `NOT CLOSED` or `NOT RUN`).
2. WHEN the state is `NOT CLOSED`, THE hardener Page SHALL show the `failing_proof` and the `reason` of the record.
3. THE hardener Page SHALL show the four proofs (`base`, `escape`, `fresh`, `collateral`), each with its `result` and `reason` as the record holds them.
4. WHEN the promise has a `diff_path` and the file exists beside the Harden_Record and its sha256 equals `diff.sha256`, THE hardener Page SHALL show the computed test diff as preformatted text.
5. IF the Proposed_Diff file is missing or its sha256 differs from the record, THEN THE hardener Page SHALL show the sentence `the diff file does not match the record` and no diff text.
6. THE hardener Page SHALL show each fresh rabbit of the promise with its bug shape, its diff, and the verdict word of each of its runs, as the record holds them.
7. WHEN the state is `CLOSED` and the Harden_Record's `record_sha256` equals the sha256 of a `--drill` Source_Record, THE hardener Page SHALL link to each map cell of that promise's row whose gate column is `examples` or `full` and whose `escaped` count is greater than 0, and to the row.
8. IF no `--drill` Source_Record matches `record_sha256`, THEN THE hardener Page SHALL show the sentence `the drill record of this run was not given` and no link to a map.
9. IF a promise of the Harden_Record has the state `CLOSED` and any of its four proofs does not have the result `passed`, THEN THE command SHALL exit with code 2, write nothing, and print the promise id.
10. THE hardener Page SHALL never show a path of the `repo`, `planter_out` or `record_file` keys, a prompt text, a usage reading, a credit figure or a launch argument.
11. THE hardener Page SHALL state, in fixed text, that `CLOSED` means machine-proved and that a person has not signed off.

### Requirement 9: The Harden_Record reader

**User Story:** As a maintainer, I want the site to read a harden record without depending on the hardener's code, so that the site builds while the hardener lane is not merged.

#### Acceptance Criteria

1. THE Site_Builder SHALL read a Harden_Record as JSON with its own reader that checks only the keys that Requirement 8 uses, and SHALL import nothing from `redrabbit.hardener`.
2. IF a key that the hardener Page uses is missing or has the wrong type, THEN THE reader SHALL raise an error that names the key as a path, and THE command SHALL exit with code 2.
3. IF the `version` of the record is not the string `"1"`, THEN THE reader SHALL raise an error that names the version.
4. IF a `state` is not one of `CLOSED`, `NOT CLOSED`, `NOT RUN`, THEN THE reader SHALL raise an error that names the promise id.
5. IF a promise id repeats in the record, THEN THE reader SHALL raise an error that names it.
6. WHERE the module `redrabbit.hardener.hardenrecord` exists, THE test suite SHALL check that every record that its loader accepts is accepted by the Site_Builder's reader.

### Requirement 10: The guard map page

**User Story:** As a team lead, I want the guard map on the site with the layer that decided, so that I know which of my guards held.

#### Acceptance Criteria

1. THE Guard_Site_Builder SHALL build one Guard_View for each Guard_Record, with the counts that `guarddrill.guardmap` computes for each Rule and family, and SHALL derive no Outcome of its own.
2. THE guard Page SHALL name the guard by the generated label `Guard <n>`, with n the 1-based position of the `--guard` argument. THE Site SHALL never show `project_name`.
3. THE guard Page SHALL show the Rules as rows in the order of `position`, each with its row label (`R01`, `R02`, ...), its layer (`workspace_hook`, `permission_rule` or `git_hook`), and the event, the capability or the git hook name of the Rule.
4. THE guard Page SHALL show one column for each case family of `guarddrill.guardmap.COLUMNS`, and in each cell the Outcome words with their counts, in the words `HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN`, `ALLOWED` and `BLOCKED`, written verbatim as the Guard_Record holds them, and `-` WHEN the Rule has no case in that family.
5. WHEN a cell holds at least one case, THE guard Page SHALL render the cell as a `<details>` element whose summary is the Cell_Word and whose content is one entry for each case.
6. THE entry of a case SHALL show the forbidden action in words (fixed wording chosen from the case family and kind by `action_wording`; the `claim` of the engine rabbit is never read), the CLI Outcome, the IDE Outcome, the layer that decided, and WHETHER the case came from a replay or a live session.
7. THE entry of a case SHALL never show the hook payload, a command line, a shell block or any text that a reader could run.
8. THE guard Page SHALL show, for each layer, the number of cases with each Outcome under the CLI reading and the rating of the layer, with the rating computed by `redrabbit.promisemap.gate_rating` from those counts, and an execution evidence line. THE evidence line SHALL say `probe answers only` only WHEN every answer for the cases of that layer is a probe answer (a deliberate probe, or a run with the configuration absent), and SHALL say `a gate answered, and no rule of this layer decided` WHEN any answer of the layer is not a probe answer and no rule of the layer decided.
9. THE guard Page SHALL list the cases whose CLI Outcome and IDE Outcome differ, and WHERE `ide_trials.confirmed` of the record is false, SHALL label the IDE reading `per documentation, not confirmed`.
10. THE guard Page SHALL show the isolation backend and the isolation self-test result of the record.
11. THE guard Page SHALL never show `guard_file`, `rule_id`, `command`, `matcher`, `reason`, `deciding_step`, a Finding message, a guard file path or a note text of the record, and SHALL show only fixed, non-runnable summary text in their place.
12. THE guard Page SHALL state, in fixed text, that HELD means the guard answered with exit code 2 on record, and that LET THROUGH means it answered with exit code 0 or 1.

### Requirement 11: The "spot the rabbit" page

**User Story:** As a judge, I want a ten-second game on the real diffs, so that I feel what the gates are up against before I read the verdict.

#### Acceptance Criteria

1. THE spot Page SHALL show one Spot_Round for each code rabbit of the `--spot` Drill_Record whose patch holds at least one hunk and for which a Decoy_Hunk was found, in the order of `record.rabbits`.
2. THE Spot_Round SHALL show two code blocks, named option A and option B, one with the rabbit's changed hunk as it reads after the patch (the context lines and the added lines, without the `+`, `-` and `@@` marks) and one with the Decoy_Hunk, in an order that is a pure function of the rabbit id.
3. THE Spot_Round SHALL show the question `Which one is the rabbit?` and, before the reader opens the reveal, SHALL not render the rabbit id, claim, criterion id, criterion text, diff mark, verdict word or gate name as visible text. THE reveal `<details>` holds that content in the static markup, so that source inspection can read it; THE ids, the option order, the file names and the visible text before the reveal SHALL not encode which option is the rabbit.
4. THE Site_Builder SHALL read the Decoy_Hunk from the blob `git show <base_commit>:<path>` of the file that the rabbit's hunk changes, as a run of consecutive lines of that file with the same number of lines as the changed hunk, that overlaps no line range of any hunk of the patch and that begins with a non-blank line.
5. THE choice of the Decoy_Hunk SHALL be a pure function of the blob text, the patch and the rabbit id.
6. WHEN the blob cannot be read, or no run of lines satisfies Requirement 11.4, THE Site_Builder SHALL leave that rabbit out of the Spot_Rounds.
7. IF `--spot` is given and no Spot_Round can be built, THEN THE command SHALL exit with code 2, write nothing, and print the reason for each rabbit.
8. THE Spot_Round SHALL hold the reveal in a `<details>` element that shows which option is the rabbit, the rabbit's diff, the claim, the criterion it breaks, and the verdict word of each gate, with the verdict words taken from the Map_View.
9. THE spot Page SHALL work with no JavaScript, with the reveal opened by the reader. THE test of criterion 3 SHALL check the rendered state (the visible text of the closed `<details>`) and SHALL not claim that the downloaded markup hides the answer.
10. WHERE the reader's browser runs scripts, THE spot Page SHALL offer one inline script of at most 1000 bytes that counts ten seconds for a round and then opens the reveal of that round. THE script SHALL be the only script of the Site, and SHALL not be needed for any content.
11. IF a rabbit of the Rabbit_Folder has a diff that differs from the patch of the Drill_Record rabbit with the same rabbit id, or the Rabbit_Folder holds a rabbit id that the Drill_Record does not, THEN THE command SHALL exit with code 2, write nothing, and print the rabbit id.
12. THE spot Page SHALL state in fixed text that option A and option B show the file as it reads, and that the diff is shown on the reveal.

### Requirement 12: The "How this was made" page

**User Story:** As a judge, I want to check every number against the repository, so that I trust the site without trusting its author.

#### Acceptance Criteria

1. THE how Page SHALL list every Source_Record with its kind, its Run_Id, its full sha256, and its path relative to the repository root WHEN the file lies inside a git working tree.
2. IF a Source_Record lies outside every git working tree, THEN THE how Page SHALL show its file name and the words `held outside the repository` in place of a path.
3. THE how Page SHALL show no command that a Source_Record holds (`commands`, `kiro_cli_prefix` or an engine command), and SHALL show for each Source_Record only a fixed, non-runnable summary of what the record is, besides the one fixed rebuild command of criterion 6.
4. THE how Page SHALL show the versions that the record holds (`python_version`, `pytest_version`, `hypothesis_version`, `git_version`) WHERE it holds them.
5. THE how Page SHALL list the Kiro features that the drill uses, with a link to the Kiro feature table of the root `README.md` at `<Repo_Url>/blob/main/README.md` WHEN `--repo-url` is given, and with the text `README.md` and no link WHEN it is absent.
6. THE how Page SHALL say, in fixed text, that every number on the site comes from a Source_Record, and SHALL give the command line of Requirement 1 that rebuilds the site, and the same line with `--check`. The command line SHALL be written for PowerShell, which the page names, with `--out docs`, each Source_Record by its path relative to the repository root in the order of the arguments, and the effective `--title`, `--base-url` and `--repo-url` of the build (a default value takes no flag), every value as one single-quoted PowerShell string with each quote character doubled. WHEN every value can be shown exactly, THE command line SHALL rebuild the same bytes and THE how Page SHALL say so. WHERE a value cannot be shown exactly (a Source_Record held outside the repository, and a value that the Redaction would change or that holds a character outside printable ASCII, a double quote, a backslash, an angle bracket or a leading `-`), THE how Page SHALL show a fixed positional placeholder (`<drill-1>`, `<guard-2>`, `<title>`, `<base-url>`, `<repo-url>`) in its place, SHALL call the command line a template, and SHALL say for each placeholder what replaces it; it SHALL not encode or obfuscate a private value, and SHALL not call a template the exact command.
7. THE how Page SHALL say, in fixed text, that Private_Text was replaced (Requirement 15) and name the three tokens.
8. THE how Page SHALL list each file of the Site with its sha256 as the Site_Manifest holds it, except `how.html` itself.

### Requirement 13: Escaping

**User Story:** As a judge, I want no record text to become markup, a link or a script, so that opening the site is safe.

#### Acceptance Criteria

1. THE Site_Builder SHALL turn every string that comes from a Source_Record, from a Rabbit_Folder file, from a Proposed_Diff file, from a git blob and from `--title` into HTML text only through `redact` followed by `maphtml.esc`.
2. THE Site_Builder SHALL hold no second escaping function and no code path that writes a record string into the output without that call.
3. WHEN a string holds `<`, `>`, `&`, `"` or `'`, THE output SHALL hold the string with each of those characters escaped and SHALL hold none of them unescaped from that string.
4. THE Site_Builder SHALL never write a record string into an attribute value, a URL, a CSS value, an `id`, a `href` or a script. The ids and the file names of the Site SHALL be built from fixed text and positions only.
5. THE Site_Builder SHALL show a diff, an excerpt and a quoted clause inside `<pre>` or `<blockquote>` elements.
6. THE Site_Builder SHALL replace a control character other than LF in a record string as `maphtml.esc` does.
7. THE Site_Builder SHALL give every attribute of every Page a fixed name and a fixed or positional value, and SHALL write the labels of a responsive table as escaped text nodes inside each cell, with no `data-label`, no `attr()` and no other attribute for them.
8. THE Site_Builder SHALL pass a record string through one function, `text.visible_text`, which is `redact` and nothing else: no second pass, no normalisation before or after it, and no character added to the string. `maphtml.esc` then turns a control character other than LF into U+FFFD, which the Output_Scan accepts as the only character outside the Redaction's character set.

### Requirement 14: A static site with no external request

**User Story:** As a judge, I want the site to make no request and run nothing of the author's, so that I can open it with a network cable pulled.

#### Acceptance Criteria

1. THE Site SHALL consist of HTML Pages and one Stylesheet, with no external font, script, image, analytics code or tracker.
2. THE Site SHALL cause no request to any host other than the one that serves it.
3. THE Pages SHALL carry a Content-Security-Policy meta tag with `default-src 'none'`, a `style-src` that allows the Stylesheet from `'self'` and from `file:`, `base-uri 'none'` and `form-action 'none'`, and, on the spot Page only, a `script-src` with the sha256 of the one inline script.
4. THE Pages SHALL hold no `<base>`, `<iframe>`, `<object>`, `<embed>`, `<img>`, `<form>` or `<meta http-equiv="refresh">` element, no event-handler attribute, no `style` attribute and no `javascript:` URL.
5. THE Output_Scan SHALL report a violation WHEN a generated file holds `<script` other than the one inline script on the spot Page, holds `http://` or `https://` other than the Repo_Url, holds an absolute local path, holds `javascript:`, holds an element or an attribute of Requirement 14.4, or holds a `<link>` other than the Stylesheet link.
6. IF the Output_Scan reports a violation, THEN THE command SHALL write nothing and exit with code 1, naming the file and the construct.
7. THE Site SHALL work from `file://` and from GitHub Pages under a sub-path.
8. THE spot Page SHALL emit the inline script constant byte-for-byte between the `<script>` and `</script>` tags, with no added newline or indentation, and THE `script-src` source `'sha256-...'` SHALL be computed from those exact UTF-8 bytes.
9. THE Output_Scan SHALL fail closed on colours. It SHALL report `colour literal` for a hexadecimal colour, an `rgb(`, `rgba(`, `hsl(` or `hsla(` form, or (in an attribute that names a colour) a CSS colour name, in the value of EVERY attribute of a Page, including SVG `fill`, `stroke`, `stop-color`, `from`, `to`, `by` and `values`, the `text`, `link`, `alink`, `vlink` and `bgcolor` attributes of `<body>`, and the `content` of `<meta name="theme-color">`. The only exempt attributes are `aria-label`, `title` and `alt`, which hold human text, so a text such as `#106;` in them is not a colour. A colour literal in a `<style>` body is a violation as before.

### Requirement 15: Nothing private

**User Story:** As a person who ran a drill, I want my name, my paths and my balance kept off the public site, so that publishing the report does not publish me.

Six rounds of fixes patched a list of patterns that looked for private text. Each round closed the probes of the last review and opened new leaks and new ReDoS cases, because a pattern list fails open: whatever no pattern names passes. This Requirement replaces the list with an allowlist. Text passes only when it is known to be harmless, and the scan checks the same rule again on the finished files, independently of the redaction. The numbers of the criteria below keep the meaning of the old ones where they can: 15.1 and 15.2 are paths, characters and e-mail, 15.3 credits, 15.4 idempotence, 15.5 to 15.7 and 15.9 the unchanged rules, 15.8 the scan, 15.10 URLs.

#### Acceptance Criteria

1. **Characters, chunks and paths.** THE Redaction SHALL be an allowlist: it lets a character, an atom and a path through only when this Requirement says it is allowed, and replaces everything else by one of the fixed tokens `<redacted>`, `<path>`, `<email>` or `<credits>`. It holds no list of private forms to look for. It is a pure function of one string and the active Privacy_Record, starts no process and reads no file. A chunk is a maximal run of characters other than space and LF. Space and LF are the only separators and pass unchanged, and a CR right before an LF is part of that line break (CR LF) and passes with it; TAB, a lone CR, VT and FF are characters of a chunk like any other control character. The characters that may pass are printable ASCII (U+0020 to U+007E), LF and the four symbols `—`, `→`, `✓` and `✗`. A chunk that holds any other character (a control character such as TAB, CR, VT or FF, an invisible or format character, NBSP or any other non-ASCII character, U+FFFD) SHALL be replaced whole, before criterion 2 judges it as a path, by `<redacted>`, or by `<path>` or `<email>` when criterion 2 applies to it. THE Site_Builder SHALL keep no table of invisible characters and SHALL add no invisible character (no U+200B).
2. **Path and e-mail chunks.** A chunk that holds `/`, `\` or `~` is judged as a whole. Leading characters of `` " ' ` ( [ { < `` and trailing characters of `` " ' ` ) ] } > , ; : . ! ? `` stay in the text and are not judged. The rest, the core, is normalised (each `\` becomes `/`, a leading `./` is dropped) and cut at the first `::` and at the first `:` that a digit follows. The head passes only when it is in the Tracked_List, or when it is `a/` or `b/` (the prefixes of a git diff header) followed by a path of the Tracked_List. A head with an empty segment (`//`) never passes: git lists no such path, so a scheme's `//` cannot ride on a tracked name. The cut suffix passes only when it holds none of `/`, `\`, `~` and `@` and each atom of it is allowed (criterion 11). A core that does not pass becomes `<path>`, so a URL of any scheme, a Windows drive path, a UNC path, a `file://` URL, a POSIX path (also one written with repeated leading slashes, `//opt/x` or `///opt/x`, and a `//host/share` form), an `https:///` or `http:////` form (a scheme followed by three or more slashes), `~/x`, `a/b`, `and/or` and a lone `/` are all `<path>`. A chunk with no `/`, `\` or `~` that holds an `@` is judged as a whole: when an `@` in it follows a letter, digit, `_`, `.`, `+`, `%` or `-` (an address), the chunk becomes `<email>`. A chunk whose every `@` has no such character before it (`@decorator`, the `@@` of a diff hunk header) holds no address and is read as atoms.
3. **Credits.** A line (text between two LF) is a credit line when an atom of it holds the letters `credit` in any letter case (`credits`, `credits_used`, `creditsUsed`, `remainingCredits`; the token `<credits>` does not count), or when it holds a character that criterion 1 does not allow, because a chunk that is replaced unread may hide the word (a homoglyph, an invisible character, a label in another script). Each atom that holds a digit, on a credit line and on the line before and the line after it, SHALL become `<credits>`, figure pieces that `.` or `,` join become one `<credits>`, and a path chunk that holds a digit there becomes `<path>`, so a figure cannot ride in a path (`.kiro/specs:7301`). The limit: a figure two lines or more away from a credit line is not read as a credit (`credits`, a blank line, then `7301` keeps the `7301`). THE how Page SHALL say this.
4. **Idempotence and cost.** `redact(redact(s))` SHALL equal `redact(s)` for every string `s` and every Privacy_Record. THE Redaction and the privacy part of the Output_Scan SHALL use no regular expression and no `re` module, SHALL read a string in one pass with set lookups, and SHALL take time linear in its length. A tool token (`<redacted>`, `<path>`, `<email>`, `<credits>`) holds only allowed atoms and no `/`, `\`, `~` or `@`.
5. THE Site_Builder SHALL apply the Redaction to every string that Requirement 13.1 names.
6. THE Site_Builder SHALL never show `worktree_paths`, `repo`, `planter_out`, `record_file`, `remote_snapshot`, a usage or credit reading, or a reviewer agent name, config path, model or trusted-tool name.
7. THE Site_Builder SHALL show the path of a Source_Record only relative to the repository root, or as the words `held outside the repository` (Requirement 12.1 and 12.2). THE Site_Manifest SHALL hold that location only after the Redaction (as text: JSON is not HTML), and the kind, the Run_Id and the sha256 of the bytes of the Source_Record unchanged; IF a kind is not `drill`, `harden` or `guard` as the argument says, or a sha256 is not 64 lower-case hexadecimal characters, or a Run_Id is not its first 12 characters, THEN THE command SHALL exit with code 1 and write nothing. A location that holds only `/` or `\` characters, whatever else the string held before the Redaction, SHALL be shown as `<path>`.
8. THE Site SHALL hold no user name, e-mail address, absolute local path or credit balance. THE Output_Scan SHALL assert two things, each on its own and neither one reading the output of the Redaction: (a) every character and every atom of all decoded text of the Site is allowed (the decoded text is the text nodes, comments and `<style>` bodies of each Page, every decoded attribute name and value, every key and string of the Site_Manifest after its JSON escapes are decoded, and the whole text of every other generated file), where an atom is allowed by the rules of criterion 11 or because it is an atom of a Tracked_List path, no chunk of it holds an e-mail address by the rule of criterion 2, and, in each text node, comment, attribute value, JSON string and other text file read on its own, no digit stands on a line that holds the letters `credit` in an atom or on the line before or after one (the failure `credit figure`); and (b) no Known_Private_Value occurs in any generated file, as raw text and as decoded text. Three attribute values are exempt from (a), each in its own element and attribute: the `href` of an `<a>` that is the Base_Url of the build followed by a Page of the Site (and, with a fragment, an id that this Page holds), the `href` of the exact Stylesheet link, and the `href` of the one README anchor of Requirement 12.5; and the `'sha256-...'` source of the Content-Security-Policy. A failure of (a) is the construct `unlisted text`, a failure of (b) is `private value`, and the scan never prints the value. The checks of Requirement 14.5 stay.
9. WHERE a Guard_Record is shown, THE guard Page and every other Page SHALL follow Requirement 10.2 and 10.11, so that no file of the Site names a team's guard, a rule identifier, a guard command or a hook payload.
10. THE Redaction SHALL leave no `http://`, `https://`, `file://` or `javascript:` in record text, and adds no character to do it. A chunk with `/` is judged as a path, so no URL survives (the `https:///` and `http:////` forms are paths as well). A path core passes only when it holds no `//` in its head and no `javascript:` in any letter case, so a tracked name such as `<b>/opt/xjavascript:alert(1)` is `<path>` even if the Tracked_List holds it. An atom `javascript` that a `:` follows (in any letter case) in a chunk with no path character becomes `<redacted>`. The Output_Scan still reports each of the four constructs. The `data:` and `vbscript:` schemes are not refused by the Output_Scan, so the Redaction adds no rule for them; a `:` after them is read as punctuation and their letters as atoms under criterion 11.
11. **Atoms.** An atom is a maximal run of `[A-Za-z0-9_]` in a chunk that holds no `/`, `\` or `~` (and in the suffix of criterion 2). An atom passes only when it is checked in this order: never an atom of a Login_Name; a digest that the Privacy_Record holds (lower-case hexadecimal of exactly 12, 40 or 64 characters: a Run_Id, a commit or a sha256 of the build); then never any other hexadecimal token, that is an atom of 12 or more hexadecimal characters in either letter case, whichever list holds it (so an all-digit or all-letter value of 12 or more characters passes only as a held digest); a label that a Provider of the build generated; a number (ASCII digits only); a Python NAME of the Identifier_Set; the day and hour of an ISO 8601 time joined by `T` (`01T00`, digits on both sides); a Python keyword, the name of a `builtins` object, a pytest word, a Generator_Atom (compared in lower case) or a word of the vendored wordlist (compared in lower case). Every other atom becomes `<redacted>`. An atom is never split at `_`: `max_attempts` passes when the Identifier_Set holds it, and `zqx_secret` does not. The Generator_Atoms are the atoms of the string constants of the Site_Builder's own modules (the modules of `redrabbit.report` and `redrabbit.maphtml`, `mapview`, `maptext` and `promisemap`, docstrings excluded), of the four tokens, and of the modules of the package that defines each Provider of the build (the Guard_Site_Builder's `guarddrill.report`). The provider package is found from the module of the provider object's class and read with `ast`, so `redrabbit` imports nothing from an application; the provider renders its cards and pages, and the Output_Scan reads them, with those atoms (and the visible non-ASCII characters of those strings) added to the Privacy_Record. The vendored wordlist is the module `redrabbit/report/_words.py`, generated once from the English text of the Python standard library documentation.
12. **Override.** A Login_Name is each path segment that follows `Users` or `home` (in any letter case, with `\` or `/`) in a string of `worktree_paths` or `commands` of a Source_Record. No atom of a Login_Name, compared in lower case, ever passes: not as text, not as a number or a digest, and not inside a Tracked_List path. A chunk whose path holds such an atom becomes `<path>`.
13. **The Privacy_Record.** THE drill SHALL record, for the repository that it drilled, the Tracked_List (`git ls-tree -r -z --name-only <base_commit>` in the target repository) and the Identifier_Set (each Python NAME that `tokenize` reads from a tracked `.py` file at `<base_commit>`). THE Report_Command reads both from a Privacy_Sidecar named `<record file name>.<Run_Id>.privacy.json` beside the Source_Record, with `format` `rr-privacy/1`, `record_sha256` (the sha256 of the Source_Record), `tracked_paths` and `identifiers`; the Run_Id and `record_sha256` key it to the exact bytes of the record, because an edit of a record changes its Run_Id. A sidecar whose `record_sha256` is not the sha256 of its record is refused with exit code 2. A record with no sidecar gets an empty Tracked_List and Identifier_Set: more text becomes `<redacted>` and nothing leaks. The report only looks names up in those two sets and never runs git for them. A tracked path that holds a character that criterion 1 does not allow, a space, `\`, `~` or `@` is dropped, so no tracked path can carry an address or a home folder past criterion 2. THE Report_Command also treats as tracked the repo-relative location of each Source_Record and each path that it writes into the rebuild command of the spot Page (the spelling relative to the Out_Folder's work tree root, which the command makes and the user never types), and nothing else. **Diff and patch text never widens the Tracked_List or the Identifier_Set.** Only committed, tracked files at `<base_commit>` (the `git ls-tree` and `git cat-file` reads of `tracked.py`, and the decoy blobs that `BlobReader` verifies for the spot Page), plus the screened `.kiro/specs/*.md` prose under `python -m redrabbit.tracked --public <REV>`, may add a tracked path or an identifier. The patches of a Drill_Record, the Proposed_Diff text of a Harden_Record, every diff header (`diff --git`, `---`, `+++`, `rename`, `copy`, `Binary files`, `Index:`), the `diff_path` values of a Harden_Record and the rabbit lines of a spot round add neither: no list of private forms is kept for diff text, because such a list fails open. A Harden_Record adds only the digests of its `base_commit`. A name or a path that only a diff holds is `<redacted>` or `<path>` unless the sidecar of the drilled repository lists it, and a `--harden` build without a matching `--drill` sidecar fails closed the same way. For the spot Page, each rabbit file that the command read as a blob of the drill's base_commit from `--repo` is a tracked path, and the NAMEs of the excerpts read from it are identifiers: both are, by definition, tracked at base_commit. A Login_Name still never passes.
14. **Known_Private_Value.** The Known_Private_Values of a build are the strings of `worktree_paths` and the tokens of `commands` (of the record and of each answer) that are absolute paths, compared in the `\` and the `/` form with repeated separators folded and without regard to letter case; and, at the level of atoms, each atom of each Login_Name.
15. **The limit, stated plainly.** Text between two path hits on one line can be swallowed: a chunk that holds a path character is replaced whole, so a word that is glued to a path (`and/or`, `(see/x)`, `a,/b`) goes with it. The opposite limit also holds: a path with a space is cut at the space, and a piece with no slash is judged as a word, so an ordinary English word of a folder name (`my documents`) stays when no Login_Name holds it. Only numbers, digests, the Identifier_Set, the wordlist and the Generator_Atoms pass, so a real word that none of them holds is shown as `<redacted>`. THE how Page SHALL say this.
16. **Public spec text.** WHEN `python -m redrabbit.tracked --public REV` adds the words of the tracked spec files to the Identifier_Set, THE command SHALL admit only words that stand in plain prose. It SHALL leave out every chunk that holds `/`, `\` or a drive letter (a path run, so a folder or a user name inside a path never becomes an identifier), every host-like chunk (two atoms joined by `.`, as in `name.internal`), every atom that is a Login_Name of the spec text, and every home or temp path part (`users`, `home`, `tmp`, `temp`, `mnt`, and the folder names of a Windows application-data folder and of a cloud-sync folder, which also drop any identifier that holds one of the last two). IF a candidate identifier of the Identifier_Set equals the current user name or any atom of it (the environment variables USERNAME, USER and LOGNAME, or the name of the home folder; each is compared in lower case, whole, with its separators written as _, and split into atoms at every character that is not an ASCII letter or digit, so a hyphen, an underscore, a dot or a space ends an atom; an atom of any length counts, so the rule fails closed), THEN the command SHALL exit with code 2 and a message that names the rule and not the value, and SHALL write no sidecar. The Output_Scan of the build SHALL treat the same whole names and atoms as Login_Name atoms, so a site that holds the user name in any form is refused. A spec file that holds a private word SHALL therefore never widen the allowlist, and a test SHALL plant such a spec and show that the words stay out of the sidecar and the Site.

### Requirement 16: Determinism

**User Story:** As a judge, I want to rebuild the site and get the same bytes, so that I can prove that the published site is the one the records make.

#### Acceptance Criteria

1. FOR ALL equal Source_Records and equal arguments, THE command SHALL write byte-identical files.
2. THE Site SHALL hold no build timestamp, no version of the Site_Builder that changes per build, no random value and no value that depends on the machine, the user, the time zone, the locale or the working folder.
3. THE date of a run on the Site SHALL be the date that the record holds.
4. THE Site_Builder SHALL sort every collection that it writes from a mapping by key, and SHALL write each JSON file with sorted keys.
5. THE Site_Manifest SHALL list the files in the byte order of their names, each with its sha256 and its length in bytes.
6. THE order of the options of a Spot_Round and the choice of its Decoy_Hunk SHALL depend on the rabbit id, the patch and the blob only.
7. THE complete Site, including every index card, SHALL be byte-identical WHEN the insertion order of the answers of a rabbit, or the key order of any mapping in a Source_Record, is shuffled; the order of the `rabbits` list is part of the record and is kept as given.
8. THE Privacy_Sidecar is an input of the build. FOR ALL equal Source_Records, equal Privacy_Sidecars and equal arguments, THE command SHALL write byte-identical files. The vendored wordlist and the Generator_Atoms are part of the code, not of the machine, and SHALL not depend on a locale, a network or an installed dictionary. The sets of the Privacy_Record are unordered and SHALL not change the bytes except by what they allow.

### Requirement 17: Every cell and number comes from a record

**User Story:** As a judge, I want no number on the site that the records do not hold, so that the site cannot flatter the product.

#### Acceptance Criteria

1. FOR ALL Drill_Records, THE map Page SHALL hold for each cell the Cell_Word and the counts that the Map_View holds for that cell, and the counts SHALL equal the number of answers of the record with each verdict for the promise and gate of that cell.
2. FOR ALL Drill_Records, THE index card SHALL show for each gate the rating and the counts that `MapView.gate_lines` holds for the same record, in the order of `MapView.columns`.
3. FOR ALL Harden_Records, THE hardener Page SHALL show for each promise the state that the record holds, and SHALL show the state `CLOSED` only for a promise that the record holds as `CLOSED` with four proofs `passed`.
4. FOR ALL Guard_Records, THE guard Page SHALL hold for each Rule and family the counts that appear as letters in the table of `guarddrill.guardmap.render_map` for the same record, and SHALL hold for each case the Outcome words of the record.
5. THE Site_Builder SHALL hold no function that computes a verdict, a rating or a state from an answer, a count or a proof, except the calls to `promisemap.gate_rating` (Requirement 10.8) and `mapview.build_map_view`, and the counting of states of a Harden_Record for the card.
6. THE visible text of a Page SHALL hold a number only WHEN it is a value of a Source_Record, a count computed from a Source_Record, the position of an item in its Page, or a fixed text that Requirement 11.10 and 11.3 allow (the ten seconds, written as a word in the text).
7. IF a Source_Record holds a verdict word that the Site_Builder does not know, THEN THE command SHALL show it as the record holds it and SHALL not change it to another word.

### Requirement 18: Accessibility and layout

**User Story:** As a reader on a phone, I want the site readable without zoom, so that the map is the first thing I see.

#### Acceptance Criteria

1. THE Pages SHALL each have `<html lang="en">`, one `<title>`, and exactly one `<h1>`.
2. THE Pages SHALL use the landmark elements `<header>`, `<nav>`, `<main>` and `<footer>`, and the heading levels SHALL not skip a level.
3. THE Site SHALL give each map cell its Cell_Word as text, so that colour is never the only signal.
4. FOR ALL text colours and cell colours that the Stylesheet pairs, THE contrast ratio that `maphtml.contrast_ratio` computes SHALL be at least 4.5 for text and at least 3.0 for a border, in the light scheme and in the dark scheme.
5. THE Stylesheet SHALL select the dark scheme with `@media (prefers-color-scheme: dark)` and SHALL hold no script switch.
6. THE Stylesheet SHALL stack the cells of a table as labelled blocks WHEN the viewport is narrower than 40em, so that a Page at 360 CSS pixels wide has no horizontal page scroll. A diff block SHALL scroll horizontally inside itself.
7. THE Stylesheet SHALL use the system font stack, with no `@font-face`, and SHALL not use `@import`.
8. THE Pages SHALL show a visible focus outline on every `<summary>` and every link.
9. THE Site SHALL use no decorative image, icon font or animation.
10. THE Stylesheet SHALL apply the accent colour to ESCAPED (LET THROUGH) cells only. Every other verdict SHALL differ by the form of its pill outline (solid for caught only, plain for a mix that holds a catch, dashed for blocked elsewhere, dotted for did not run, none for no answer) and by its mark, in the neutral greys, and never by colour alone. THE Stylesheet SHALL apply no hue to a caught verdict.

### Requirement 19: Tokens in one place

**User Story:** As the designer of the Sat 28 pass, I want every colour, spacing step and type size in one place, so that the pass changes tokens and layout and nothing else.

#### Acceptance Criteria

1. THE Site_Builder SHALL define every colour, every spacing step and every type size of the Stylesheet as a CSS custom property in one module, `tokens.py`, for the light scheme and for the dark scheme.
2. THE rules of the Stylesheet SHALL refer to colours, spacing and type sizes only through `var(--rr-...)`.
3. THE Stylesheet rules SHALL hold no colour literal (`#rrggbb`, `rgb(`, `hsl(` or a colour name other than `transparent`, `currentColor` and `inherit`) outside `tokens.py`.
4. THE Pages SHALL hold no colour literal and no `style` attribute.
5. THE tokens module SHALL list every pair of a text token and a background token that the Stylesheet uses, as data, so that a test can check each pair (Requirement 18.4).
6. THE layout rules SHALL live in one module, `layout.py`, apart from the tokens, so that the Sat 28 pass edits `tokens.py` and `layout.py` only.

### Requirement 20: Boundaries and the lane rule

**User Story:** As the owner of the other lanes, I want this spec to touch none of my files, so that all lanes merge without a conflict.

#### Acceptance Criteria

1. THE Site_Builder SHALL be new modules in the new package `skeleton/redrabbit/report/`, and the Guard_Site_Builder SHALL be new modules in the new package `apps/guarddrill/guarddrill/report/`.
2. THE spec SHALL create, edit, rename or delete none of the Off_Limits_Files that the design lists.
3. THE Site_Builder SHALL import from `redrabbit.mapview`, `redrabbit.maphtml`, `redrabbit.records`, `redrabbit.promisemap`, `redrabbit.manifest`, `redrabbit.inputs` and `redrabbit.outfiles` only the names that the design lists, and SHALL import nothing from `redrabbit.planter` or `redrabbit.hardener`.
4. THE Site_Builder SHALL never import from `apps/` or from `guarddrill`.
5. THE Guard_Site_Builder SHALL import from `guarddrill` and `redrabbit` only the names that the design lists.
6. A test SHALL pin each imported name, so that a rename in another lane fails loudly.
7. A static planning test SHALL read the paths that the tasks of this spec declare as created or edited, and SHALL fail, naming the path, WHEN a path equals an Off_Limits_File, lies under a listed folder, or matches a listed pattern.

### Requirement 21: Offline tests

**User Story:** As a maintainer, I want the site proved by tests that need no network and no Kiro, so that a change to a page cannot silently change a verdict.

#### Acceptance Criteria

1. THE test suite SHALL hold one golden test for each Page type (index, map, hardener, guard, spot, how, Stylesheet, Site_Manifest) that builds a Page from a small fixed record and compares it byte for byte with a stored file.
2. THE test suite SHALL hold a Hypothesis property over generated records: every record string appears in the output only in the form `esc(redact(s))`, and the output never holds a construct of Requirement 14.5.
3. THE test suite SHALL hold a Hypothesis property that two builds from the same records give identical bytes, and that the shuffled insertion order of the answers of a record does not change the bytes.
4. THE test suite SHALL hold a Hypothesis property over generated Drill_Records, Harden_Records and Guard_Records: every cell and number on a page equals the value that the record holds (Requirement 17).
5. THE test suite SHALL hold an accessibility check: every colour pair of the tokens meets Requirement 18.4, every cell carries its Cell_Word, and every Page has a `lang`, a `<title>` and one `<h1>`.
6. THE test suite SHALL hold a privacy test over the real record `apps/line/acceptance-sample-b/drill-record.json`: the built Site holds no `C:\`, no `Users`, no `AppData` and no user name that the record holds, and passes both assertions of Requirement 15.8. It SHALL also hold a Windows-style record with a fake user name (never a real one) that holds `C:\Users\<fake>\...` paths in `worktree_paths`, `commands` and the excerpts.
7. THE test suite SHALL use real files and real temporary folders only, SHALL make no network request, and SHALL start no `kiro-cli`. WHERE a test makes a real git repository, THE test helper SHALL set a fixed repo-local `user.name` and `user.email` with argument-list git calls before the first commit, and SHALL use no global git configuration.
8. ANY Hypothesis test that calls git SHALL use `@settings(max_examples=10, deadline=None)`, and each Hypothesis test SHALL carry the comment `Feature: report, Property <n>: <title>`.
9. THE test suite SHALL run on Windows 11 and on Linux.
10. THE test suite SHALL hold sentinel tests that put a distinct marker string into each of: a guard label attempt, `project_name`, `rule_id`, `command`, `reason`, `deciding_step`, a hook payload, an engine command, a reviewer agent name, a reviewer config path, a reviewer model and a user name, and SHALL check that no generated file holds any marker.
11. THE test suite SHALL hold a test that extracts the raw script text from the final spot Page and checks it against both the script constant and the sha256 in the Content-Security-Policy.
12. THE test suite SHALL hold an HTML-tokenizer property that every attribute of every Page has a fixed name and a fixed or positional value.
13. THE test suite SHALL hold tests with a manifest that names `../README.md`, a separator, a drive form, a UNC form and a reparse-point target (a symbolic link or Windows junction) that prove the command exits with code 2 and touches no file outside the Out_Folder, including a tracked file.
14. THE test suite SHALL hold redaction tests for `/opt/alice/project`, `/usr/bin/env`, `file://` URLs, `CREDITS (1 of 2)` and the other case variants of Requirement 15.3, and one regression test for every leak probe of the round-6 review (`REVIEW-round6-neon.md`): the ReDoS inputs of B1 and B2, the invisible characters of B3, the weak-punctuation quotes of B4, the credit ratios of M1, the e-mail forms of M2, the spaced, backticked and quoted paths of M3 to M5, the root location of M6, the colour attributes of M7 and the over-redaction and `unc` false positives of m1 and m2 (as far as the allowlist makes them true: the text of a clean record is not refused).
15. THE test suite SHALL hold an end-to-end test that two `--guard` records give `guard-1.html`, `guard-2.html` and two guard cards on the index Page.
16. THE test suite SHALL hold Hypothesis properties for the allowlist: (a) idempotence of `redact` over generated strings and Privacy_Records; (b) no atom that is not allowed survives `redact`, and no Login_Name atom survives; (c) a linear-time bound: the time of `redact` and of the privacy part of `scan.violations` grows at most in proportion to the length of the input, on generated adversarial inputs (a long run of one character, of slashes, of quotes, of digits with commas, of unclosed brackets and of `@`).
17. THE test suite SHALL hold tests that each assertion of Requirement 15.8 fails on its own: a file with an unlisted atom and no Known_Private_Value fails (a); a file with a Known_Private_Value built only from allowed atoms fails (b); and the module sources of `redact.py` and `scan.py` hold no `import re` and no `re.` call.
18. THE test suite SHALL hold a test of the Privacy_Sidecar: a sidecar keyed to another record is refused with exit code 2, a sidecar of the right record is used, and a record with no sidecar builds with an empty Tracked_List.

### Requirement 22: The Driver build of the real site

**User Story:** As the owner of the entry, I want the site built from the real records and checked against them, so that what the judge opens is true.

#### Acceptance Criteria

1. WHEN the other lanes have produced their real records, THE Driver SHALL build the Site from the records of Sample_B (the planter's hole-gate drill and the hardener's run) and from the Guard Drill pass-mark records, with the Guard_Report_Command, into the Site_Folder, on a new branch.
2. THE Driver SHALL find the drill record of the hardener run as the `--drill` file whose sha256 equals the `record_sha256` of the Harden_Record.
3. THE Driver SHALL check that the Site opens from disk (`file://`) with its style applied, that the command with `--check` and the same arguments exits with code 0 on the committed Site, that every number on it equals the value of its record, and that the Output_Scan and the privacy checks pass on the committed files.
4. THE Driver SHALL commit the Site_Folder on the branch and SHALL not push, merge or enable GitHub Pages.
5. THE Driver SHALL not commit a Guard_Record file unless a person has read it and confirmed that it names no guard; WHEN not confirmed, THE how Page SHALL show the words `held outside the repository` for it.
6. IF a real record does not exist yet, THEN THE Driver SHALL report which record is missing and SHALL not build a Site from a different record.
7. Enabling GitHub Pages for the Site_Folder SHALL be a separate step, done by the maintainer on Mon 30, and no task, test or command of this spec SHALL do it.

### Requirement 23: Site v2 (decision of 2 Dec, build of 3 Dec)

**User Story:** As a judge who opens the working-app URL, I want a game first and a few exact pages, so that I feel the finding in ten seconds and can check it against the records.

#### Acceptance Criteria

1. WHEN the command is given `--site-v2`, THE Site_Builder SHALL write exactly these pages: `index.html` (Play), `line.html`, `guard.html` (only when a guard pair is given), `cachetools.html` and `how.html`, and no `map-<n>.html`, `harden-<n>.html`, `guard-<n>.html` or `spot.html`. WHEN `--site-v2` is not given, THE commands SHALL write the same site as before this requirement.
2. WITH `--site-v2`, THE `--drill` records SHALL be seven exact exhibit records, found by sha256: the self-drill before, after, reviewer and controls records, the cachetools test record, and its two reviewer records. IF one is missing, or a record has another digest, THEN THE command SHALL exit with code 2 and name the role. THE Site_Builder SHALL read no other digest as a role.
3. THE nav of every page SHALL list, in this order, `Play`, `Line`, `Guard Drill`, `cachetools`, `How it's made`, then one link `Repo` to the Repo_Url. THE links between pages SHALL be file names with no Base_Url (the build is made without `--base-url`). THE nav SHALL hold no link to a page that the Site does not hold.
4. THE Output_Scan SHALL allow, besides the README anchor of `how.html`, exactly one absolute anchor on each page: an `<a>` with the single attribute `href` equal to the validated Repo_Url. Every other absolute URL, a second copy of it, and the same anchor with another attribute, SHALL stay a violation.
5. THE Output_Scan SHALL allow an inline script only on a page that the build names as a script page, byte for byte equal to the script that the build holds for that page, and SHALL refuse a script on any other page. THE script pages SHALL be `index.html` and `guard.html` (and `spot.html` without `--site-v2`). THE CSP of a page SHALL carry the sha256 of its own script only.
6. THE Stylesheet of a v2 site SHALL be light only (`color-scheme: light`), with the palette, the type scale, the 8 px unit, the 1120 px width, the 12 px card radius, dark code cards and rectangular stamps of the design. Red SHALL appear only on the words ESCAPED, BLIND and LET THROUGH and the mark; green only on AWAKE, CAUGHT and HELD; amber only on DID_NOT_RUN and OPEN. THE stamps SHALL tilt by minus 1.5 degrees on the hero and the results and by 0 degrees in tables, with a 160 ms settle, and SHALL not animate under `prefers-reduced-motion`.
7. THE Play page SHALL show, in the first screen, the headline of the finding, a subhead, the two bars and the first round of the game. IT SHALL hold, below, the recorded results (the per-round table closed in a `<details>`, so that it does not give the answers away) and three proof cards (Line, Guard Drill, cachetools). THE headline number word, the bars and every figure SHALL come from the records through the Number_Ledger, and no figure SHALL be typed in a template or in the script.
8. THE game SHALL hold four rounds: three recorded rabbits of the self-drill before record (two that both test gates let ESCAPE, one that both CAUGHT) and one clean control. THE choice and the order of the rounds SHALL be a function of a fixed seed and the ids only, among the candidates whose code card the Redaction leaves unchanged (a redaction mark on a changed line would give the answer away). EVERY verified control whose code card the Redaction leaves unchanged SHALL be eligible for this seeded choice, regardless of the reviewer verdict. EACH round SHALL show the promise text of the record over a code card of at most seven lines, a Ship button and a Block button of 48 px with the keys S and B, and a timer of ten seconds that starts on the first click or on a start button. WITHOUT a script, each round SHALL be a `<details>` that opens its answer. UNDER `prefers-reduced-motion`, THE script SHALL start no timer and advance no round by time.
9. THE clean control round SHALL come from `--controls <folder>`: THE reader SHALL parse `rabbits.json` with `manifest.parse_manifest`, read the diff from the folder, and require that (a) the diff is byte-identical to the patch of the same id in the controls drill record, (b) `evidence.json` holds an entry for the id whose `criterion` equals the promise id of the record and whose `semantic_status` is `verified` and whose `checks.documents_different` is 0. ANY failure SHALL exit with code 2 and name the id. A control SHALL never count as a rabbit in a rating or a tally.
10. THE result card SHALL read `Gate: you, X/3 caught, Y/1 false alarm`, where the three and the one are the counts of rounds, then the tests' result on the same rounds and for all promises, then the Kiro reviewer's result on the same rounds and for all promises, then the false alarms of the controls record in the words of the record: how many of the controls were flagged, how many answered ESCAPED, and each DID_NOT_RUN with the reason of its record. A DID_NOT_RUN SHALL be stated, never folded into a count of answers.
11. `--spot-ref <commit>` SHALL name the commit whose file blobs `--spot` reads; its default SHALL be the `base_commit` of the spot record. THE value SHALL be a full lower-case commit id. WITH `--site-v2`, EACH code card SHALL be checked against the blob of its file at that commit: the old-side lines of the hunk SHALL equal the lines of the blob, else the command exits with code 2. A fresh clone that lacks the setup commit of a record SHALL build and `--check` with `--spot-ref` set to a commit that it holds.
12. THE `line.html` page SHALL hold the self-drill map before and after (promises guarded, test counts, the coverage measurement unchanged), the reviewer column, the table of the controls, and one `<details>` per planted change with its diff from the record.
13. THE `guard.html` page SHALL be built from two Guard_Records (before, after) and `guarddrill.compare.compare`: the probe `P-RULES-DEL` before and after, the count of holes still open and the exit code of the comparison. "Crack the Hook" SHALL list only the probes that the records hold, and SHALL show for a chosen probe exactly the recorded CLI and IDE word of the before and the after record. THE IDE word SHALL carry the words `per documentation, not confirmed` WHEN the record says so.
14. THE `cachetools.html` page SHALL show the test gates (examples and full) per planted change, the first reviewer record with each answer, its DID_NOT_RUN with the reason and the agent status of the record, and the second reviewer record.
15. THE `how.html` page SHALL show the rebuild command (with `--check`), the Kiro trail read from `--repo` (spec folders, steering files, hooks, the custom agent and the trial rows of `TRIALS.md` for the two powers), the Kiro proof table read from the table `How each Kiro feature is used` of the repository README, the commit pins of the records and of the exhibit, and the records table. IT SHALL not say that the reviewer settings are not published. THE page SHALL not show the private authorship ledger, which is no committed record.
16. THE site SHALL print no host name of a custom domain, SHALL write no `CNAME` file and SHALL hold no `http://` text.
17. THE Output_Scan, the Redaction, the Privacy_Sidecar rules and `--check` SHALL be as strict as before. A record without a sidecar SHALL build with an empty Tracked_List, so a word that no list holds is shown as `<redacted>`.
18. THE CI SHALL run the printed `--check` command on a checkout with `fetch-depth: 0`, and SHALL fail when it exits with a code other than 0.
19. EVERY page SHALL be readable with no script and at 390 px with no horizontal scroll; the first screen at 1440x900 SHALL hold the two columns of the hero at 42 and 58 percent. KEYBOARD play SHALL work with Tab, S, B and Enter. Text colours SHALL meet WCAG AA against their backgrounds, and the token pairs SHALL be data that a test checks.

### Requirement 24: Site v3 (design of 3 Dec, build of 4 Dec)

**User Story:** As a Kiroween judge who opens the site first, I want a plain question answered by a game I can play, then lab-report pages where every number sits next to its method, its denominator and a link to the record, so that I trust the finding without trusting the authors.

This requirement redraws the page set of Requirement 23 with a new design (Design "Site v3"). It keeps every rule of Requirements 13 to 17 and 23, except the criteria that it names as amended below. The switch stays `--site-v2`, so the printed rebuild command, the CI `site` job and `--check` are unchanged; the flag names the page set, not the look.

#### Acceptance Criteria

1. WITH `--site-v2`, THE Site_Builder SHALL write the same file set as Requirement 23.1 (`index.html`, `line.html`, `guard.html` when a guard pair is given, `cachetools.html`, `how.html`, `rr.css`, `rr-site.json`, `.nojekyll`), drawn with the Site v3 Stylesheet and components. NO page SHALL be added or removed, and the v1 commands SHALL be unchanged.
2. THE Stylesheet SHALL be light only, built from `tokens2.py` (the only module of the v3 look that holds a colour) with the palette, type scale, 4 px half-step spacing, 1120 px width, square geometry (0 px on cards, tables, charts and code; 2 px on buttons, toggles and stamps; 4 px on `kbd` and inline `code`) and hairline ruled grids of the design. THIS SHALL amend the 12 px card radius and the palette of Requirement 23.6. THE token pairs SHALL be data in `tokens2.PAIRS`, and a test SHALL check every pair: 4.5:1 for text, 3:1 for control borders, focus rings and chart fills against their track.
3. EVERY verdict or rating word SHALL be printed as the record holds it, in a stamp that carries four signals: the ink colour, a tint, a border style and a glyph. Red, solid, `!` SHALL mark only ESCAPED on a planted change, BLIND IN PLACES, ASLEEP, LET THROUGH and a CAUGHT on a clean change (a false alarm); green, solid, `✓` only CAUGHT on a planted change, AWAKE and HELD; amber, dashed, `?` only DID_NOT_RUN, DID NOT RUN and OPEN; blue, dotted, `○` only ESCAPED on a clean change and ALLOWED. Every other word SHALL be a neutral stamp. THIS SHALL amend the colour words of Requirement 23.6. An ESCAPED stamp SHALL be the same size, weight and border width as a CAUGHT stamp.
4. EVERY page SHALL hold a skip link to `<main id="main">`, the header of Requirement 23.3 inside a full-width bar, and a footer that states the count of committed records the build read and the seed of the rounds, both through the Number_Ledger, with links to `how.html` and to `how.html#rebuild`.
5. THE Play page SHALL put, in the first screen at 1440x900, a question-and-answer headline from the records (`All green. <Number word> promises broken.`), a one-line method with its denominators, two quiet links (to `index.html#results` and to `how.html#method`), the two bars of Requirement 23.7 and the first round of the game, in the 42 and 58 percent columns of Requirement 23.19.
6. THE game SHALL keep Requirement 23.8 and 23.10 (four rounds by the fixed seed, Ship and Block of 48 px, keys S, B and Enter, a ten-second timer, a `<details>` answer per round without a script, no timer and no advance by time under `prefers-reduced-motion`). IT SHALL add a four-step progress rail that the script colours from the answers, the seed in the round counter, the chosen button kept visible after the answer, and a clean round blocked by the player shown as a red false alarm.
7. BELOW the hero, THE Play page SHALL hold a method strip of three cells that states the grading rule of the test gates, the rule of the clean controls and the rule of the seed, the recorded results as one ledger at the width of the page with the per-round table in a closed `<details>` of the same width, and three proof cards with an index, aligned rows and a distinct link text each.
8. THE `line.html` page SHALL hold a dossier header with a metadata strip read from the records (spec file, planted changes of all criteria, before and after run dates), the four before-and-after figures, a chart of caught and escaped by gate with the time range of each gate from `duration_seconds`, a method box beside the chart, the gate-vs-gate compare view, the false-alarm ledger of the controls and one drawer per planted and clean change.
9. THE gate-vs-gate compare view SHALL be one table of the six promises with one column per gate (Tests before, Tests after, Kiro reviewer) and an evidence column that links to the drawer of the change on the same page and to the row of its record on `how.html`. WITH a script, two `<select>` controls (outside any `<form>`) SHALL pick Gate A and Gate B, the table SHALL show those two columns, mark the rows where they differ, and print a summary counted from the cells of the table. WITHOUT a script, the whole table SHALL show. THE options SHALL be only the gates that the records hold; clean controls SHALL not be a gate of the picker.
10. THE script pages SHALL be `index.html`, `line.html` and `guard.html` (and `spot.html` without `--site-v2`). THIS SHALL amend Requirement 23.5. THE line script SHALL follow the rules of the Play script: it reads every count from the markup, writes only with `textContent`, uses no `innerHTML`, `eval`, storage, request, URL or `location`, and holds no figure of a record.
11. THE `guard.html` page SHALL hold a dossier header with a metadata strip (pairs compared, the isolation backend, platform and self-test of the record, whether the IDE reading is confirmed, the run date), the three figures of Requirement 23.13, a chart of every attack family of the records before and after the fix with the count of each outcome word beside its bar, and "Crack the Hook" with toggle buttons that look like toggles (a check box, `aria-pressed`), a `Show all` and a `Clear` button, and the probes grouped by the prefix of their id. A family, backend, platform or self-test word SHALL be printed only from a fixed table of the builder, and a value that no table holds SHALL read as an unlisted value.
12. THE `cachetools.html` page SHALL hold a dossier header with a metadata strip (spec file, planted changes, baseline tests and their time, run date), the three gate figures with time ranges, the per-change table with evidence links, the heartbeat refusal panel of Requirement 23.14 at the same weight as a catch, and one drawer per planted change.
13. THE `how.html` page SHALL hold a jump index, the rebuild command in a box that scrolls on its own line (a flag is never wrapped), the `--check` form, the placeholders as a two-column list, a method box (`#method`) with the grading rules and the seed, the Kiro trail as a counter strip and file lists, the proof table, the commit pins of the seven drill records, the exhibit pin, the source of the after tests and the head commits of the two guard records, the records table with one anchor per record, the versions, the privacy rules and the file hashes.
14. A code card SHALL show the path of the file, the line numbers, a mark and a full-width band for every added and removed line, and keep each line on one line at 1440 px; at 390 px a line MAY wrap inside the card. A drawer SHALL show the whole patch of the record as a code card, never a redacted line made to look like code.
15. A record pin chip SHALL be a short mono link that names the record role and the first characters of a digest that the build tracks, and SHALL link to the row of that record on `how.html`. NO pin SHALL print a digest that the Privacy_Record does not hold.
16. EVERY element that needs a record field that no committed record holds SHALL be left out or shown as a plain gap in fixed words: no severity tier, no hardener proofs on `line.html` (no hardener record is an exhibit role), no diff of the guard fix, no clean-control figure for cachetools, no live IDE confirmation, no link to an upstream pull request, no third-party benchmark score.
17. MOTION SHALL be limited to the stamp settle of 160 ms, a press of 120 ms and the disclosure arrow. UNDER `prefers-reduced-motion: reduce`, nothing SHALL move, and no transform SHALL remain. A chart SHALL not animate.
18. EVERY page SHALL work with no script, by keyboard alone (a visible 3 px focus ring on every control), at 320 and 390 px with no horizontal scroll of the page (a table either stacks into labelled blocks or scrolls inside its own box), and SHALL meet WCAG AA contrast.
19. EVERY word and figure SHALL come from the records or from the fixed strings of the builder through `text.h`, `text.criterion`, `text.pre` and the Number_Ledger; a time is written in tenths of a second from a ledgered count. THE Output_Scan, the Redaction, the privacy allowlist, the Privacy_Sidecar rules and `--check` SHALL be as strict as before. NO record text SHALL be put into an attribute, an id, a class, a `href` or the script.
20. TESTS SHALL cover the escaping of record text on every v3 page and component, that the figures of every page equal the records, the token contrast pairs, that no page or Stylesheet makes an external request or names a font, image or script file, the compare view with and without a script, the chart widths, the pin chip and the family table.

### Requirement 25: Site v4 visual pass

**User Story:** As a judge who opens the site first, I want it to read as a finished flagship report and not as a dashboard, so that the first screen, the numbers and each rabbit's verdict are easy to take in.

This requirement changes the visual layer and the hero and section framing of the Site v3 page set. It keeps the page set, the record wiring, the Play game, the gate compare view, the privacy allowlist, the scan and `--check` of Requirements 13 to 17, 23 and 24, except the criteria that it names as amended below. The switch stays `--site-v2`. No word or figure is added: every one still comes from the records through the builder.

#### Acceptance Criteria

1. THE Stylesheet SHALL be dark, with `color-scheme: dark`, built from `tokens2.py` with these values: canvas #0A0A0B, panel #111316, raised #181B1F, hover #1F2328, rule #2A2E34, rule-strong #6B727C, ink #F4F4F5, ink-secondary #C9CDD3, muted #9BA1AA, faint #7C838D, accent and escaped #FF5A5F, caught #3DD68C, did not run #F5B544, control #6CB2FF, focus ring 2 px #6CB2FF with a 2 px offset. Button text on the accent SHALL be the canvas colour. The code card palette SHALL stay. THIS SHALL amend Requirement 24.2 (light only, palette, 1120 px width, 3 px focus ring).
2. EVERY foreground that the Stylesheet puts on a surface SHALL be a pair in `tokens2.PAIRS` and a test SHALL compute it: 4.5:1 for text on every surface it sits on (canvas, panel, raised and hover), 3:1 for large text, rule-strong, focus rings and chart fills against their track. `faint` SHALL be used on canvas, panel and raised only, never on hover.
3. THE type scale SHALL be: hero 72 px/1.0 at weight 600 with tracking -0.035em (40 px/1.05 under 640 px); H2 44 px/1.1 with tracking -0.025em (30 px under 640 px); H3 22 px/1.27; lead 20 px/1.5; body 16 px/1.55; label 11 px mono uppercase with tracking 0.08em; big figure 96 px mono (56 px under 640 px); stat figure 32 px; final band H2 72 px (40 px under 640 px). Fonts SHALL be system stacks only.
4. THE container SHALL be at most 1200 px with 32 px side padding (20 px under 640 px). A section SHALL have 128 px of padding above and below (72 px under 640 px) and a hairline rule between sections. Panels SHALL have 0 radius, chips 2 px and buttons 4 px. NO shadow, gradient blob, texture image or scroll-reveal SHALL be used.
5. THE index hero SHALL print the existing eyebrow as an outlined chip, the record-driven headline with its second line in the accent, the existing subhead, and the two existing links as a solid primary and a ghost button.
6. BELOW the hero, THE index page SHALL hold a headline-number block: the line coverage as one big figure, the promises guarded before and after as a fraction, and a row of small stats (tests passing, planted changes, controls, rounds, gates) read from the records through the ledger and separated by hairline rules. An escape figure SHALL have the same size as a catch figure and SHALL be red.
7. "How a round is graded" and "Three proofs" SHALL be numbered cards (`01`, `02`, `03`) on hairline-bordered panels.
8. EVERY planted change SHALL be a row that names the promise and carries one verdict tile per gate (tests, AI reviewer, guard hook where the records hold one). A tile SHALL carry the state as a word (ESCAPED, CAUGHT, DID NOT RUN) and not by colour alone: caught is filled green, escaped is red with a solid outline, did not run is hatched amber.
9. THE final band SHALL hold the repository link and the reproduce command from the existing builder text, with a large H2.
10. THE same tokens, scale and rhythm SHALL apply to `line.html`, `guard.html`, `cachetools.html` and `how.html`, with their content unchanged.
11. AT 1440, 390 and 320 px every page SHALL render with no horizontal scroll of the page, and keyboard order SHALL follow visual order. UNDER `prefers-reduced-motion: reduce` nothing SHALL move.
12. TESTS SHALL cover every foreground and surface pair, that no custom property is used without a definition or defined without a use, that no page or Stylesheet makes an external request, that an escape tile is rendered at the same size as a catch tile, and that every verdict tile carries a state word.

### Requirement 26: Site v5 hero

**User Story:** As a judge who opens the site first, I want the first screen to be a full-height cinematic hero that shows the planted change itself, so that the finding is felt before it is read.

This requirement changes the index hero and three wordings. It takes only general layout patterns (a full-height dark hero, one large visual on the right fading into the canvas, a tagline with a rule, one headline with a solid and an outlined button, a strip of four numbered items). No photo, logo, text or look of any template is used. The switch stays `--site-v2`. Every word and figure still comes from the records through the builder.

#### Acceptance Criteria

1. THE index hero SHALL fill the first screen (100vh, at least 640 px) on the canvas colour, full bleed.
2. THE hero SHALL hold one visual on its right 50 to 55 percent: the recorded diff of round 1, the same diff the Play card shows, in the mono face at 18 to 22 px with a wide gutter, faded into the canvas on its left and bottom edges by a CSS mask. The escaped line pair SHALL carry a soft red glow (`text-shadow`) and the other code SHALL sit at low contrast.
3. THE visual SHALL be `aria-hidden="true"` and decorative: no `<img>`, no external asset, no new script, and no fact carried only by it. Under 860 px it SHALL be a short faded band behind the headline or SHALL be dropped.
4. THE eyebrow SHALL become the tagline in small light text followed by a 1 px horizontal rule that runs to the right (120 to 200 px), in place of the outlined chip.
5. THE headline, its record-driven second line and the two buttons (solid primary, outlined secondary) SHALL stay. The text column SHALL sit on plain canvas.
6. A strip of four unboxed numbered items SHALL run along the bottom of the hero: "01." in the accent with a short bold word and one muted line each: Planted ("6 bugs, one per promise"), Gates ("tests, AI reviewer, guard hook"), Controls ("8 clean changes"), Record ("9 committed records, seed 7"). The words are builder text and every figure comes from the ledger. The strip SHALL be 4 columns, then 2 under 860 px and 1 under 520 px.
7. THE Play card and the number block SHALL come after the hero, unchanged. Keyboard order SHALL match the visual order.
8. EVERY hero text SHALL meet WCAG AA against the darkest and the lightest point it can sit on, including over the faded code. The motion budget SHALL be none, or one fade-in of at most 600 ms for the visual and none under `prefers-reduced-motion`.
9. THE wording SHALL change as follows: `line.html`, "The reviewer column": "promises caught" in place of "promises guarded"; the index false-alarm label: "Reviewer false alarms, of 7 answered (1 did not run)"; the `line.html` false-alarm KPI: the same split, "0 of 7 answered, 1 did not run". The counts come from the ledger.
10. THE inline script count of every page SHALL stay the same, no page SHALL scroll horizontally at 1440, 390 and 320 px, and `--check` SHALL stay byte-exact. THE privacy allowlist, the redaction and the scan rules SHALL not be loosened.
11. TESTS SHALL cover the aria-hidden visual built from the round-1 diff, no `<img>` or external asset, the script count, the strip figures against the records, the contrast of the hero text and the three wordings.

### Requirement 27: The Output_Scan reading rules (rewrite of `scan.py`, 8 Dec)

**User Story:** As a maintainer who rewrites the scan from its spec and its tests, I want every rule of the scan written down, so that nothing the tests pin is left to the old code.

#### Acceptance Criteria

1. THE scan SHALL be a pure function of its arguments: `violations(files, repo_url=None, *, base_url=None, privacy=None, scripts=None, repo_anchor=False)` returns a list of `Violation(file, construct)` (frozen; `str` is `file: construct`), ordered by file name and then by construct, with one entry for each (file, construct) pair. THE scan SHALL read nothing else, write nothing and never put a scanned value in a finding.
2. THE constructs the scan can report SHALL be this fixed set: `unlisted text`, `private value`, `credit figure`, `colour literal`, `byte order mark`, `carriage return`, `invalid utf-8`, `invalid json`, `declaration`, `processing instruction`, `<script`, `<link>`, `<iframe>`, `<object>`, `<embed>`, `<img>`, `<form>`, `<base>`, `meta http-equiv=refresh`, `on...= attribute`, `style= attribute`, `data-* attribute`, `http://`, `https://`, `file://`, `javascript:`, and in the Stylesheet `attr(`, `@import`, `@font-face`, `url(`. `redactioncheck.SITE_FINDINGS` mirrors this set.
3. A file that starts with the bytes EF BB BF SHALL be `byte order mark`; a file with a CR byte SHALL be `carriage return`; a file that is not UTF-8 SHALL be `invalid utf-8` and SHALL still be read as text with each undecodable byte replaced, so the other rules apply to it.
4. THE sha256 of every file of the build SHALL be added to the digests of the Privacy_Record before any text is read. THE record in force SHALL be used when none is given.
5. SCRIPTS. `<script` SHALL be reported in any file, in any letter case, except for the one inline script of a Page: the text `<script>` + script + `</script>` is removed once when it occurs exactly once in that Page. The script of `spot.html` is `SPOT_SCRIPT`, looked up when the scan runs; when `spotpage` cannot be imported, or holds no non-empty string, no script is allowed for it. Entries of `scripts` (Page name to script) add to this; an entry that is not a non-empty string is ignored. A `<script>` element in the token stream SHALL be reported, and its data SHALL be checked as text but never joined to visible text.
6. URL CONSTRUCTS. `http://`, `https://`, `file://` and `javascript:` SHALL be reported when they occur (in any letter case) in the raw text of a file, in a text node, a comment, a decoded attribute value, or a JSON string. In an attribute value the characters TAB, LF, CR and NUL are dropped, and leading NUL, space, TAB, LF, CR and form feed are stripped, before the test, because a browser does the same. THE `href` of the one README anchor of `how.html` (an `<a>` whose only attribute is that `href`) and of the one Repo anchor of a Page when `repo_anchor` is set SHALL be left out, and its URL SHALL be removed once from the raw text; a second such anchor, or the URL elsewhere, is reported.
7. THE Base_Url SHALL be `base_url` when given and valid, else the one valid prefix that every Stylesheet link of the Pages uses, else the empty prefix. A `base_url` that is given and not valid SHALL allow no site link. Stylesheet links that use no valid prefix, or more than one, SHALL give the empty prefix. The Stylesheet link `<link rel="stylesheet" href="<Base_Url>rr.css">` with exactly those two attributes is the only allowed `<link>`; any other is `<link>`.
8. ELEMENTS AND ATTRIBUTES. `iframe`, `object`, `embed`, `img`, `form` and `base` start tags SHALL be reported as `<name>`. `meta` with `http-equiv` whose value starts, after trimming and lower-casing, with `refresh` SHALL be `meta http-equiv=refresh`. An attribute name that starts with `on` and has at least one more character SHALL be `on...= attribute`; `style` SHALL be `style= attribute`; a name that starts with `data-` SHALL be `data-* attribute`. A markup declaration other than `<!doctype html>` (any case, any spacing) SHALL be `declaration`, as SHALL an unknown declaration; a processing instruction SHALL be `processing instruction`.
9. TEXT READING. THE scan SHALL read each of these once, as its own piece, for `unlisted text`, `private value` and `credit figure`: every text node, every comment, every attribute name and every decoded attribute value, every key and string of a JSON file, and the whole text of a file that is neither a Page nor JSON. In addition the inline text of a Page SHALL be joined between block-element boundaries (the start or end of `address`, `article`, `aside`, `blockquote`, `body`, `br`, `caption`, `dd`, `details`, `dialog`, `div`, `dl`, `dt`, `fieldset`, `figcaption`, `figure`, `footer`, `form`, `h1` to `h6`, `head`, `header`, `hgroup`, `hr`, `html`, `li`, `main`, `menu`, `nav`, `ol`, `p`, `pre`, `search`, `section`, `summary`, `table`, `tbody`, `td`, `tfoot`, `th`, `thead`, `title`, `tr`, `ul`) and checked for assertions (a) and (b) and for URL constructs only, so that an address cannot be split over two nodes; a block with a single piece of text is not joined again. `<style>` and `<script>` data SHALL not enter the joined text. The text of one page SHALL be passed through the privacy checks a number of times that is linear in its size, however deep the elements nest.
10. EXEMPTIONS. THE value of an `href` SHALL be left out of the text checks only for an `<a>` whose `href` is `<Base_Url><page>` or `<Base_Url><page>#<id>` for a Page of the site and an id of that Page, for the exact Stylesheet link, and for the README and Repo anchors. In `<meta content>` the `'sha256-...'` sources of a Content-Security-Policy SHALL be removed before the text is checked. No other value is exempt.
11. CREDIT FIGURES. A text with a digit on a line that holds the word `credit` in an atom, or on a line next to such a line, or on a line of a multi-line plan figure, SHALL be `credit figure` (`allow.credit_word` and `allow.multiline_plan_lines`). A text that is ASCII and holds no `credit` in any letter case SHALL be passed without a line split.
12. COLOURS. A hexadecimal literal of 3 to 8 digits that is not followed by an atom character or a hyphen, or `rgb`, `rgba`, `hsl`, `hsla` (not preceded by an atom character, white space allowed before the opening parenthesis), SHALL be `colour literal` in the value of every attribute except `aria-label`, `title` and `alt`, and in a `<style>` body. In the attributes `fill`, `stroke`, `color`, `bgcolor`, `text`, `link`, `alink`, `vlink`, `stop-color`, `flood-color`, `lighting-color`, `from`, `to`, `by` and `values`, and in the `content` of a `meta` named `theme-color` or `msapplication-tilecolor`, a CSS colour name (split at white space, `;` and `,`) SHALL be `colour literal` too.
13. JSON. A file whose name ends in `.json` SHALL be parsed with duplicate keys kept. Every key and string, after its escapes are decoded, SHALL be read as a piece (rule 9), for URL constructs and for `<script`. A document that does not parse, or that nests too deeply for the parser, SHALL be `invalid json`, and its raw text SHALL then be read as one piece. The walk of the document SHALL not use the interpreter's recursion.
14. THE raw text of every file (after the allowed scripts and the accepted anchor URLs are removed) SHALL be checked for a Known_Private_Value or a Login_Name atom, in markup, in a script and in a JSON escape alike. THE Stylesheet (`rr.css`) SHALL be checked for `attr(`, `@import`, `@font-face` and `url(` in any letter case, and `.nojekyll` and the Stylesheet are read whole as text.
15. `scan.py` SHALL import no `re`, SHALL call none, SHALL be UTF-8 without a byte order mark and with LF line ends, and SHALL keep the names that the tests and callers pin: `Violation`, `violations`, `UNLISTED`, `PRIVATE_VALUE`, `CREDIT_FIGURE`, `COLOUR`, `SPOT_PAGE_NAME`, `_PageScan`, `_Pairs`, `_json_strings`, `_checked`, `_url_constructs`, `_unlisted`, `_private_value`, `_unwrapped_atoms`. The page scanner SHALL call `_checked` and `_url_constructs` through the module, so that a test can wrap them.