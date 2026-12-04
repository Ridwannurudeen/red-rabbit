# Design Document

## Overview

The report turns stored records into a static site. One run of `python -m redrabbit.report` (or, with Guard Drill pages, `python -m guarddrill.report`) reads the records that the arguments name and writes a folder of HTML Pages, one Stylesheet and a manifest. The folder opens from `file://` and from GitHub Pages under a sub-path. It makes no request, runs no script that a reader needs, and holds no number that a record does not hold.

Almost everything exists. The design adds a page builder and a site shell. It does not add a gate, a verdict, a rating, a count or an escaping rule. A drill record becomes cells through `mapview.build_map_view`. Text becomes HTML through `maphtml.esc`. Contrast is measured with `maphtml.contrast_ratio`. A Guard_Record becomes counts through `guarddrill.guardmap`. Ratings come from `MapView.gate_lines` (drill) and `promisemap.gate_rating` (guard layers).

New pieces:

- `skeleton/redrabbit/report/`: the shell (tokens, layout, page frame, redaction, scan, output folder, manifest), the drill pages (index, map, evidence), the hardener reader and page, the spot page, the how page, and the command line.
- `apps/guarddrill/guarddrill/report/`: the Guard_View, the guard Page, a provider that plugs into the shell, and the Guard_Report_Command.
- Tests, goldens and one folder README for each new folder.

The site folder is `docs/` at the repository root. The Driver's last task builds it from the real records and commits it on a branch. Enabling Pages is a separate step.

### Research summary

Facts read from the code and the other specs on this branch. Nothing here is new research.

| Finding | Source | Effect on the design |
|---|---|---|
| `maphtml.render_html` builds a whole page: a `<table>` with rows `row-<r>`, cells `cell-<r>-<c>` and a `<details>` per cell with rabbit, diff and answers. It has a CSP meta tag, no script and no link. It owns `esc`, `contrast_ratio` and the palettes. | `skeleton/redrabbit/maphtml.py` | The site reuses `esc` and `contrast_ratio` by import, copies the id scheme and the evidence order, and does not call `render_html` (it returns a whole document with its own styles and title). |
| `mapview.build_map_view(record)` holds the header, the columns, the rows, the cells (`label`, `caught`, `escaped`, `did_not_run`, `rabbits`) and the gate lines (`rating`, counts). `CellView.label` is lower case (`caught`, `escaped`, `did not run`, `no rabbit`). | `mapview.py` | Cell_Words are taken verbatim from `label`. The accent class is chosen by `cell.escaped > 0`, a number the Map_View already holds. The header's reviewer lines (agent name, config path, model, trusted tools, built from `ReviewerSettings` at `mapview.py` lines 136-153) are private and are never rendered. |
| The planter adds `CellView.note` and `RowView.not_tested` (default `""`) and the label `NOT TESTED`. | planter design, "Engine edits" | The site reads both fields with `getattr(..., "")`, so it builds before and after the planter merges. A pin test proves that the site shows the text when the fields exist. |
| `guardmap.render_map` is text only. It counts per Rule and family with `_contributions`, `COLUMNS`, `_CELL_LETTERS` and `_CTL_LETTERS`. | `apps/guarddrill/guarddrill/guardmap.py` | The Guard_View imports those names (pinned by a test) and checks its counts against the table of `render_map`. It never recounts from raw verdicts. |
| A Guard_Record entry holds `cli`, `ide`, `deciding_step`, `reason`, `source`; the engine rabbit holds `claim` and a runnable `payload`. `record.project_name` is the folder name of the drilled project. Rule `guard_file`, `rule_id`, `command` and `matcher` come from the team's own guard files. | `apps/guarddrill/guarddrill/record.py`, `model.py` | The guard Page shows fixed action wording chosen by the recorded case family and kind, never the `claim` (the binder builds it from the case id, the first line of the case note and the raw rule id, cuts the whole string at 400 characters, and the shipped notes hold literal commands) and never the payload. It shows a label in place of `project_name`, and none of the guard's own text, `reason` or `deciding_step` (D11). |
| `harden-record.json` version 1 holds `state`, `failing_proof`, `reason`, `proofs`, `diff_path`, `diff{sha256,bytes,files}`, `fresh_rabbits[]` with `runs`, and also `repo`, `planter_out`, `record_file`, `usage`, `session.prompt_text`. | hardener design, "Data Models" | The reader checks the keys the page uses and ignores the rest. The private keys are never read into the page model. |
| The record `apps/line/acceptance-sample-b/drill-record.json` holds `C:\Users\<name>\...` in `commands`, `worktree_paths`, and stdout excerpts. | the file | Redaction is a requirement, not a nicety (D5). The real-record privacy test uses this file. |
| `__main__._dispatch` already routes `live`, `containment`; the hardener design changes it to route `harden`; the planter changes `replay.py`. | `__main__.py`, hardener design H1 | This spec edits neither file (D1). |
| GitHub Pages "deploy from a branch" offers `/` and `/docs`. `.nojekyll` turns Jekyll off. | GitHub Pages documentation | The Site_Folder is `docs/` (D3). |
| Chrome treats a `file://` page as an opaque origin, so `style-src 'self'` alone may block a linked stylesheet there. CSP allows a `file:` scheme source. | CSP Level 3 | The CSP is `style-src 'self' file:` and the Driver opens the site from disk to confirm (D7). |

### Design decisions

| # | Point | Decision | Reason |
|---|---|---|---|
| D1 | The `report` entry point (Requirement 1.4) | **`python -m redrabbit.report`** is the command. It is a new package with its own `__main__.py`. The word `report` in `python -m redrabbit report` is optional and is registered by a one-line join step that this spec does not build. | `__main__.py` is edited by the hardener lane (routes `harden`) and `replay.py` by the planter lane. A module run needs no edit to either. The join step is one `if argv and argv[0] == "report"` line in `_dispatch` that the owner adds after the hardener merges, and a test (conditional, skipped until then) checks that both entry points agree. |
| D2 | Who builds the guard pages (Requirement 1.3, 1.5) | **`python -m guarddrill.report`** builds the whole site, including the guard pages. `python -m redrabbit.report` refuses `--guard` with a message that names it. The shell in the skeleton takes a `Provider` list. The Guard_Site_Builder parses its guard arguments once, builds typed providers (one per Guard_Record) and hands them to the skeleton through a closure that owns the parsed sources (D20). | The skeleton never imports from `apps/`, and the two apps stay in two folders. A runtime lookup of `guarddrill` from the skeleton (an import by name, an entry point, a subprocess) would be the skeleton depending on an app. A provider that is passed in keeps the dependency pointing up. Entry-point registration would also need an edit to `apps/guarddrill/pyproject.toml`, which the wiring lane edits. One command still builds the whole site: `python -m guarddrill.report` takes every flag of the other command. |
| D3 | The Site_Folder (Requirement 3) | **`docs/` at the repository root.** The commands accept an Out_Folder inside a git working tree only when it is that folder. | Pages "deploy from a branch" offers the root and `/docs` only. The root holds the repository. A `site/` folder would need a GitHub Actions workflow, which is one more file to trust and to keep right. Refusing every other folder in a working tree stops a mistyped `--out` from writing into source. A temp folder outside any working tree is always allowed, which is where the tests build. |
| D4 | One shared way to render a cell | `cells.py` builds each map cell and its Evidence_Block from `RowView`, `CellView`, `RabbitView` and `AnswerView`, with the same ids and the same order of parts as `maphtml`. The guard Page uses the same shell and the same CSS classes for its cells. | One place decides how a cell looks, so a change to the cell design changes every page. |
| D5 | Private_Text (Requirement 15) | **An allowlist, applied before escaping to every record string, and a scan that asserts the same rule again on the finished files.** Characters: printable ASCII, LF and `— → ✓ ✗`; a chunk (text between white space) with any other character is replaced whole. A chunk that holds `/`, `\`, `~` or `@` passes only as a tracked path of the drilled repository (after `\` becomes `/` and a `:line` or `::node` suffix is cut); else it is `<path>` or `<email>`. An atom (`[A-Za-z0-9_]+`) passes only as a number, a digest, a Python NAME of the tracked source, a Python or pytest word, a word of the vendored wordlist or a word of the generator's own strings; else it is `<redacted>`. Digits on a line that holds `credit` or `credits`, and on the lines next to it, are `<credits>`. A login name found in `worktree_paths` or `commands` never passes, tracked paths included. The drill records the tracked list and the identifiers; an old record gets a sidecar keyed by its hash. The report only looks names up in those sets and never runs git. Redaction and the privacy scan use no `re` module. | Six rounds of pattern fixes each closed the last review's probes and opened new leaks and new ReDoS cases, because a list of private forms fails open. An allowlist fails closed, and an unknown form is `<redacted>`. The cost is text: on one real record (445 stdout lines, a 3k-word stand-in wordlist) the wordlist alone kept 31% of the stdout lines intact, the wordlist plus the identifiers of the target repository kept 76%, and stderr (tool logs) kept none. The lines that are lost hold snake_case names such as `max_attempts` and `_fn`, which is why the identifiers are recorded. A sidecar is needed for an old record because editing the record would change its Run_Id. A scan that is independent of the redaction catches a defect in the redaction itself. Decision of the design call of 28 Nov, options A (more patterns), C (known values only) and D (drop the evidence) rejected: A and C fail open, D throws the evidence away. Known limit: text between two path hits on one line can be swallowed (Requirement 15.15). |
| D6 | Links and `--base-url` (Requirement 4) | **Flat folder, links by file name.** Without `--base-url` every link is `name.html`. With it every link is `<Base_Url>name.html`. | A flat folder with relative names works from `file://`, from `https://host/` and from `https://host/repo/` with no `<base>` tag. `--base-url` exists for a host that rewrites paths. It is validated as a path so that it cannot carry a scheme or a script. |
| D7 | Content-Security-Policy | A meta tag on every Page: `default-src 'none'; style-src 'self' file:; base-uri 'none'; form-action 'none'`, plus `script-src 'sha256-<hash>'` on the spot Page. | Defence in depth next to escaping. The hash is computed from the one script constant at build time, so it is deterministic. The `file:` source keeps the stylesheet working when a browser treats `file://` as opaque. If the Driver finds a browser that still blocks it, the fix is one string in `shell.py`. |
| D8 | "Spot the rabbit" (Requirement 11) | Each round shows two code blocks **as the file reads** (the hunk after the patch, and an unchanged hunk of the same file) and reveals the diff and the verdicts on click. The decoy comes from `git show <base>:<path>` with `--repo`. | A block with `+` and `-` marks gives the answer away, so the marks are in the reveal. The answer is not rendered until the reader opens the `<details>`; the static markup holds it, so source inspection can read it, and the page claims no more than that (D21). The record holds the patch but not the file, so the decoy needs the file. `git show` of a commit reads the object database and writes nothing. The flag is an addition to the scope's list, named in Requirement 1.2. |
| D9 | The Harden_Record reader | The site has **its own reader** of the keys it uses. It imports nothing from `redrabbit.hardener`. | The hardener builds in parallel and may not be merged. Reading JSON needs no code of theirs. A conditional test checks that the site accepts what their loader accepts once it exists. |
| D10 | Card fields for a drill (Requirement 5.4) | The drill record holds no project name and no run id. The card shows the **spec folder** and the **base commit** in place of "project", and a **Run_Id** that is the first 12 hex characters of the sha256 of the record file. | A name that is not in the record would be typed by hand. The sha256 is checkable by anyone with the file. |
| D11 | What the guard Page leaves out (Requirement 10) | Label instead of `project_name`; row labels `R01..`; layer and event, capability or hook name per Rule; **no** `guard_file`, `rule_id`, `command`, `matcher`, `reason`, `deciding_step`, Finding message, note, engine command or payload. The label is generated as `Guard <n>`; no flag sets it. The forbidden action is fixed, non-runnable wording that the page chooses from the recorded case family and kind (Requirement 10.6, read with 10.2, 10.7, 10.11 and 15.9); the engine rabbit's `claim` is never read, because `binding._claim` joins the case id, the first line of the case note (the shipped notes hold literal commands, and a generated permissiveness Control note holds the rule id and the matched text) and the raw rule id, then cuts the whole string at 400 characters, so no part of it is safe to publish. Row headings and case metadata are values of closed vocabularies (the hook events, the capability or captured tool names, the git hook names, the case families, kinds and sources that the native modules define); a value outside its vocabulary is shown as a fixed neutral word and is never echoed. "Layer that decided" names a layer only when the record shows a deciding rule: a primary or `also` contribution whose recorded word under that reading is HELD, LET THROUGH, ALLOWED or BLOCKED, the primary first; a binder refusal, DID NOT RUN, NOT DECIDED with no deciding `also` contribution and a deliberate config-absent probe show `No decision recorded`, and a reading that differs from the other reading is stated by itself. A page with zero Rule rows says `No rules recorded`, whatever the findings hold. The card lists only the layers with recorded execution evidence (a recorded word other than DID NOT RUN), not every discovered layer. | Guard Drill's own rule is that its outputs may name a team's guard, and the catalogue notes and claims can hold the action itself as a command. Fixed wording by family and kind says what was tried and nothing that a reader could run or that the team wrote. A discovered guard file proves nothing about what ran, and a rule that did not decide did not decide. Everything that the team wrote stays off the page. |
| D12 | Committing a Guard_Record (Requirement 22.5) | The Driver commits a Guard_Record only after a person has read it and confirmed that it names no guard. Without that, the record stays outside the repository and the how Page says `held outside the repository` with the sha256. | The existing Guard Drill rule says that the repository never holds a guard name or path, and the pass-mark records come from two public guards. The sha256 still lets the Driver prove the page against the file. |
| D13 | The Output_Scan runs in the command | `scan.violations(files)` runs before the write and fails closed (exit 1). The tests run the same function. | The properties prove that the builder cannot emit a violation. The runtime scan proves it for the one real build that matters. |
| D14 | "No hand-typed number" | A **NumberLedger** passes every number the builder computes (counts, positions, lengths) through `ledger.count(n, source)`. A test checks the visible digits of each Page against the digits of the Source_Record and the ledger. Template text holds no digit; the spot's ten seconds is the word `ten` in text and the constant `10` in the script. | A rule that cannot be tested is a wish. The ledger is small and the test is mechanical. |
| D15 | Tokens and layout in two modules | `tokens.py` holds every value (colours for both schemes, spacing steps, type sizes) and the list of text and background pairs. `layout.py` holds the rules and refers to `var(--rr-...)` only. | The Sat 28 design pass edits those two files and nothing else. A test forbids a colour literal outside `tokens.py`. |
| D16 | Stacked tables on a phone | Each table cell starts with a `<span class="rr-label">` text node that holds the escaped gate or family name. The label is visually hidden on a wide viewport (the column header says it) and shown as a block above the cell content below 40em, where the table becomes stacked blocks. | A map with three gate columns fits a phone, and a guard table with eleven families does not. One rule serves both. The label is an escaped text node, so no cell carries `data-label`, `attr()` or any attribute for it, and every attribute of every Page has a fixed name and a fixed or positional value. |
| D17 | The README link (Requirement 12.5) | `--repo-url` is the one absolute URL. Without it the how Page names `README.md` as text. | The Site root is `docs/`, so the repository README is not served by Pages. A relative link would be dead. The URL is validated by pattern. |
| D18 | `--check` | The command can rebuild in memory and compare with the Out_Folder, file list included: a file that the new Site does not hold is reported as extra, whatever its name or content. | It turns "the published site is the one the records make" into a command that exits 0 or 1, for the Driver and for a judge. |
| D19 | Verdict words | Words are shown as the record or the Map_View holds them: `caught`, `escaped`, `did not run`, `NOT TESTED` on the map; `HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN` on the guard Page; `ASLEEP`, `BLIND IN PLACES`, `AWAKE`, `NOT RATED` for ratings. A word the site does not know is shown unchanged. | Changing case or wording would be a second source of how a verdict reads. |
| D20 | How the guard providers reach the shell (Requirement 1.13) | `guarddrill.report.cli` parses `--guard` **once**, builds one `GuardProvider` per Guard_Record with the generated label `Guard <n>`, and passes `main(rest, providers=load)` where `load` is a closure that owns the parsed guard paths. The skeleton calls `load()` at step 3 of the check order, after the `--drill` and `--harden` files, and gets typed providers back. The skeleton never re-parses a namespace and never sees a `--guard` string. | A factory over a re-parsed namespace can lose a `--guard` value between the two commands. A closure over already-parsed sources cannot. |
| D21 | The reveal of the spot page (Requirement 11.3, 11.9) | The answer sits inside a closed `<details>`. Rendered, it is hidden until the reader opens it. In the static markup it is present, so a reader who views the source can find it. Ids, option order, file names and every visible text before the reveal are the same for a round whichever option is the rabbit. | A page with no script cannot hide text from the source. The honest claim is about the rendered state, and the tests check the rendered state. |
| D22 | The inline script (Requirement 14.8) | The renderer writes `<script>` + `SPOT_SCRIPT` + `</script>` by string concatenation, with no template newline or indentation, and computes the `sha256-` source from `SPOT_SCRIPT.encode("utf-8")`. | The CSP hash covers the exact bytes between the tags. One added newline would break it. |
| D23 | Private fields stay out of every view | No page model has a field for a reviewer agent, config path, model or trusted tool, for `reason` or `deciding_step` of a guard entry, for a record's `commands`, `kiro_cli_prefix` or an engine command, or for `remote_snapshot`. The how Page shows a fixed, non-runnable summary for each kind of record and the one fixed rebuild command. | A field that is never read cannot leak. A sentinel test per field proves it (Requirement 21.10). |
| D24 | Markdown in a criterion text (Requirement 6.10) | **Two spans only**: `**strong**` and inline code, read by a small parser in `text.criterion` after the whole text is redacted, each fragment escaped by `h`. No Markdown library, no other construct. When the visible text or a fragment would change under redaction, the text is shown plain. | Real criteria hold `**[AC-1] Success path**` and `` `retry_call` ``, and the map showed the marks raw. Two spans cover what the specs use; a full Markdown renderer would bring links, images and raw HTML that the site must never emit. Redacting the whole text first catches a path that a span boundary would cut; the visible-text check catches a path that a delimiter splits (`**C:**\Users\x`). |
| D25 | The rebuild command (Requirement 12.6) | **One PowerShell command line**, values in single quotes with every quote doubled, the effective options included, and a fixed positional placeholder for each value that the page cannot show exactly. Such a command is labelled a template. | PowerShell is the primary platform. A single-quoted string expands nothing, so a file name with `$`, `;` or a backtick cannot run when copied. A redacted or outside value cannot appear on the page, and an encoded copy of it would leak it; a labelled placeholder says what the reader must supply. |
| D26 | What the run owns at each target (Requirement 3.14 to 3.17) | `check_out_folder` pins the `(st_dev, st_ino)` of the Out_Folder or of its nearest existing parent and reads the manifest once, through a no-follow handle. `preflight` returns the prepared state: for every file that the run may write or delete and for `rr-site.json` it holds one `Seen` (absent, or identity, size and sha256 of a regular file read without following a link), and the manifest must still be the one that the check read. `write_site` accepts only that state and checks, before every overwrite, stale delete, manifest replacement, rollback delete and retry, the folder and the target against it; it writes through its own staging file and makes the final replace itself. A failed run takes back the files it created and still verifiably owns. | A manifest lists names, and a name is a claim of ownership at the start, not a licence to overwrite whatever stands there later. The observation of an object (not only of a name or of its bytes) tells a swapped inode and an edit in place from the file that was seen; absence is observed too, so a file that was absent can be created only while it is absent. `outfiles.write_text_file` writes its bytes before its own `os.replace`, so a check made before that call proves nothing about the replace; using it only to prepare a staging file puts the last check right before a replace that this module makes. Portable Python has no replace or delete relative to a folder handle on Windows and no compare-and-replace anywhere, so the one system call after the last check stays a stated limit. |

## Architecture

```mermaid
flowchart TD
    A[argv] --> C1[cli.main]
    G[guarddrill.report.cli.main] -->|"same flags; typed providers passed in"| C1
    G --> GP[GuardProvider per Guard_Record]
    C1 --> R1[read Source_Records<br/>drill, harden, guard]
    R1 --> MV[mapview.build_map_view]
    R1 --> HR[hardenread.load]
    GP --> GV[guardview.build_guard_view<br/>uses guardmap counts]
    C1 --> SP[spot inputs: Rabbit_Folder, git show]
    MV --> B[build.build_site]
    HR --> B
    GV --> B
    SP --> B
    B --> SH[shell.page + cells + tokens + layout]
    SH --> F[(files in memory: name to text)]
    F --> SC[scan.violations]
    SC -->|none| W[outdir.write_site<br/>atomic, manifest last]
    SC -->|violation| X[exit 1, nothing written]
    F --> CK[--check: compare with Out_Folder]
```

The build is a pure function of the plan. Every read happens before it and every write after it.

```
build_site(plan: SitePlan) -> SiteFiles          # pure: no I/O, no clock, no environment
```

### Module layout

```
skeleton/redrabbit/report/                 # NEW package. Never imports from apps/.
  __init__.py       # docstring only
  __main__.py       # python -m redrabbit.report -> cli.main()
  README.md         # NEW: what the package does, the two entry points, the privacy rule
  cli.py            # argument parsing, the fixed check order, exit codes; main(argv, providers=None)
  sources.py        # SourceFile, read_source, run_id, work_tree_root, repo_relative
  plan.py           # SitePlan, DrillSource, HardenSource, SpotInput, Card, SourceInfo, Provider, SiteFiles
  redact.py         # redact(text) -> text: the allowlist pass, tokens; no `re`
  allow.py          # Privacy_Record, the active-record context, the atom lexer, the allowed classes
  _words.py         # the vendored wordlist (data only, generated once from the standard library documentation)
  generator.py      # Generator_Atoms: the atoms of the Site_Builder's own string constants, read with `ast`
  publicsrc.py      # Public_Source_Atoms: the words of the committed specs, exhibit folders, cachetools context and README, from git blobs of one pinned commit
  privacyfile.py    # read and check a Privacy_Sidecar; Login_Names and Known_Private_Values of a record
  text.py           # h(text), pre(text), NumberLedger; the only module that calls maphtml.esc
  tokens.py         # every colour, spacing step, type size; PAIRS; css_variables()
  layout.py         # the rules; stylesheet() -> str
  shell.py          # page(), nav, header, footer, links, CSP, class names
  cells.py          # map cell, evidence block, answer, legend
  drillpage.py      # map page
  index.py          # index page and cards
  hardenread.py     # HardenView, load_harden, HardenError
  hardenpage.py     # hardener page
  gitblob.py        # read_blob(repo, base, path) -> str | None
  spot.py           # parse_hunks, build_rounds (pure, blob reader injected)
  spotpage.py       # spot page, SPOT_SCRIPT, script_hash
  howpage.py        # how page
  build.py          # build_site, manifest
  scan.py           # violations(files) -> list[Violation]; the allowlist and private-value assertions; no `re`
  outdir.py         # check_out_folder, write_site, compare_site
apps/guarddrill/guarddrill/report/         # NEW package.
  __init__.py       # docstring only
  __main__.py       # python -m guarddrill.report -> cli.main()
  README.md         # NEW
  cli.py            # parses --guard once, builds the GuardProviders, calls redrabbit.report.cli.main(providers=closure)
  guardview.py      # GuardView and build_guard_view (pure)
  guardpage.py      # guard page from a GuardView
  provider.py       # GuardProvider
skeleton/tests/
  test_report_redact.py  test_report_tokens.py  test_report_shell.py  test_report_cells.py
  test_report_hardenread.py  test_report_spot.py  test_report_outdir.py  test_report_cli.py
  test_report_scan.py  test_report_golden.py  test_report_a11y.py  test_report_privacy.py  test_report_sentinels.py
  test_report_scope.py  test_report_props.py
  test_report_redact.py  test_report_allowlist.py  test_report_round6.py
  _report_support.py  _report_strategies.py
  golden_report/                         # the stored pages (index, map, harden, spot, how, css, manifest)
apps/guarddrill/tests/
  test_report_guard.py  test_report_guard_props.py  test_report_guard_cli.py
  golden/report-guard.golden.html
```

Every new folder has a README, except the Site_Folder `docs/`, which holds only the files of the Site (Requirement 4.2). The design creates no `docs/README.md` and no other file in `docs/` besides the Site files and `rr-site.json`; the description of the Site lives in `skeleton/redrabbit/report/README.md`. `skeleton/tests/golden_report/` has a README that says the files are stored output of `test_report_golden.py` and how to regenerate them by hand.

### Off-limits files

This spec creates, edits, renames and deletes none of the files below. It imports from some of them and runs no command of theirs. The list is taken from the planter design ("Engine edits"), the wiring design ("Off-limits files", "Edited files outside the new modules") and the hardener design ("Off_Limits_Files table", "Engine-file change table"). A static planning test holds it as the literal tuple `OFF_LIMITS`.

| Path | Owner | Change |
|---|---|---|
| `skeleton/redrabbit/__main__.py` | hardener | routes `harden`; the optional `report` join step would be a third line here (D1) |
| `skeleton/redrabbit/gate.py` | hardener | `isolation` argument of `SeededPytestGate` |
| `skeleton/redrabbit/hardener/` (whole folder) | hardener | created |
| `skeleton/tests/test_harden_*.py`, `skeleton/tests/_harden_*.py` | hardener | created |
| `apps/line/acceptance-hardener-sample-b/`, `apps/line/tests/test_check_acceptance_hardener.py` | hardener | created |
| `skeleton/redrabbit/replay.py` | planter | registers `plant` |
| `skeleton/redrabbit/drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `_guard.py` | planter | aliases, `launched`, `read_root` |
| `skeleton/redrabbit/records.py` | planter | `DrillRecord.not_tested` |
| `skeleton/redrabbit/drillcmd.py` | planter | reads `planter-record.json` |
| `skeleton/redrabbit/mapview.py`, `maptext.py`, `maphtml.py` | planter | the `NOT TESTED` cell |
| `skeleton/redrabbit/outfiles.py` | planter | `write_bytes_file` |
| `skeleton/redrabbit/launchfail.py` | planter | created |
| `skeleton/redrabbit/planter/` (whole folder) | planter | created |
| `skeleton/tests/test_plant_*.py`, `skeleton/tests/_plant_*.py` | planter | created |
| `skeleton/README.md`, `apps/line/README.md` | planter | document `plant` |
| `apps/line/acceptance-planter-sample-b/`, `apps/line/tests/test_check_acceptance.py` | planter | created |
| `skeleton/redrabbit/mcpserver/` (whole folder) | wiring | created |
| `skeleton/pyproject.toml` | wiring | adds the `redrabbit-mcp` script |
| `skeleton/tests/test_mcp_*.py`, `skeleton/tests/_mcp_*.py` | wiring | created |
| `apps/guarddrill/guarddrill/mcpserver.py`, `apps/guarddrill/guarddrill/isolate.py` | wiring | created, edited |
| `apps/guarddrill/pyproject.toml`, `apps/guarddrill/README.md` | wiring | build system, script, one section |
| `apps/guarddrill/power/`, `apps/line/power/`, `apps/line/docs/` (whole folders) | wiring | created |
| `apps/guarddrill/tests/test_mcpserver.py`, `_support.py`, `test_isolation_unit.py`, `test_prop_catalogue_roundtrip.py` | wiring | created or edited |
| `README.md` (repository root) | wiring | Kiro_Feature_Table and Status lines |
| `.kiro/specs/planter/`, `.kiro/specs/wiring/`, `.kiro/specs/hardener/` | other lanes | the specs themselves |

Consequences:

- **No registration edit.** `python -m redrabbit.report` and `python -m guarddrill.report` are modules with their own `__main__.py`. `python -m redrabbit report` is the optional join step of D1.
- **No README edit.** The root README still says "The hosted report ... does not exist". Its owner updates that line after this spec merges. This spec documents the command in its own folder READMEs and on the site.
- **No change to `guarddrill/cli.py` or `guardmap.py`.** They are Guard Drill's own files, not another lane's, but the existing tests pin their text. The new package imports from them.
- **No packaging edit.** `skeleton/pyproject.toml` already finds `redrabbit*`, so the new package ships. The Site needs no package data, because the Stylesheet is generated from `tokens.py` and `layout.py`.
- **Imported names** (the pin test of Requirement 20.6 holds this list): from `redrabbit.maphtml`: `esc`, `contrast_ratio`. From `redrabbit.mapview`: `build_map_view`, `MapView`, `RowView`, `CellView`, `RabbitView`, `AnswerView`, `GateLineView`. From `redrabbit.records`: `DrillRecord`, `CodeRabbit`, `GuardRabbit`, `drill_record_from_dict`. From `redrabbit.promisemap`: `gate_rating` (guard layers only; the design never calls `gate_ratings`). The guard page also takes `RATING_FORM` and `started_time` from `redrabbit.report.drillpage`, so a layer card and the start time look as they do on the map Page. From `redrabbit.manifest`: `parse_manifest`, `MANIFEST_NAME`. From `redrabbit.inputs`: `InputError`. From `redrabbit.outfiles`: `write_text_file`. From `guarddrill.guardmap`: `COLUMNS`, `LAYERS`, `_contributions`, `_CELL_LETTERS`, `_CTL_LETTERS`, `render_map`. From `guarddrill.record`: `load_record`, `GuardRecord`, `RabbitEntry`, `RecordError`. From `guarddrill.readings`: the six Outcome constants.

## Components and Interfaces

### The command line (`cli.py`)

```python
EXIT_OK, EXIT_FAILURE, EXIT_USAGE = 0, 1, 2

def build_parser(guard: bool = False) -> argparse.ArgumentParser
def main(argv: Sequence[str] | None = None, providers: ProviderLoader | None = None) -> int
```

`ProviderLoader` is `Callable[[], Sequence[Provider]]`. The Report_Command passes `None`. The Guard_Report_Command parses its `--guard` values once, keeps the parsed paths in a closure, and passes that closure; calling it reads and decodes each Guard_Record and returns the typed providers (it raises `InputError` that names `--guard` and the file). The skeleton `main` never receives a `--guard` string. `build_parser(guard=False)` has no `--guard`, and a parse of `--guard` gives the message of Requirement 1.5. Both parsers register a hidden `--guard-label` option only to refuse it with the message that labels are generated as `Guard <n>` (Requirement 1.8); no flag sets a label.

Check order (Requirement 1.10), the first failure exits with code 2 and writes nothing:

1. argparse, the `--guard` refusal, the `--guard-label` refusal, at least one record (a `--drill`, a `--harden` or a provider loader), `--spot` with `--rabbits` and `--repo`.
2. `--title` (non-empty after strip, at most 120 characters, no control character), `--base-url`, `--repo-url`.
3. Each Source_Record is read as bytes. A drill file goes through `json.loads` and `records.drill_record_from_dict`. A harden file goes through `hardenread.load_harden`. A Guard_Record is read and decoded by the loader closure of the Guard_Report_Command (`guarddrill.record.load_record`), which the skeleton calls here, after the `--harden` files, so the order of Requirement 1.10 holds. Errors name the argument and the file.
4. Links: each `HardenSource` gets the index of the `--drill` whose sha256 equals its `record_sha256`, or `None`. `--spot` must equal the bytes of one `--drill`. A CLOSED promise with a proof that is not `passed` refuses here (Requirement 8.9).
5. Spot inputs: the Rabbit_Folder is read with `manifest.parse_manifest` (a pure function) and compared with the Drill_Record, then the rounds are built (the blob reader is `gitblob.read_blob`).
6. The Out_Folder (`outdir.check_out_folder`).
7. `build.build_site(plan)`.
8. `scan.violations`. With `--check`: `outdir.compare_site`.
9. `outdir.write_site`.

### Sources (`sources.py`)

```python
@dataclass(frozen=True)
class SourceFile:
    kind: str                 # "drill" | "harden" | "guard"
    data: bytes
    sha256: str               # of data
    run_id: str               # sha256[:12]
    location: str             # repo-relative path with "/", or "held outside the repository"
    name: str                 # file name only

def work_tree_root(path: Path) -> Path | None     # walk parents for a ".git" entry; no subprocess
def repo_relative(path: Path) -> str | None       # "/"-joined path under the root, or None
```

`location` never holds an absolute path. A file inside a working tree gets its relative path. A file outside gets the fixed words of Requirement 12.2.

### Redaction (`redact.py`, `allow.py`, `generator.py`, `_words.py`)

```python
def redact(text: str, privacy: Privacy | None = None) -> str     # redact.py; privacy defaults to the active record
@dataclass(frozen=True)
class Privacy:                                                  # allow.py
    tracked: frozenset[str]        # the Tracked_List, "/" separated, ASCII only
    identifiers: frozenset[str]    # the Identifier_Set
    logins: frozenset[str]         # lower-case atoms of the Login_Names
    private_values: tuple[str, ...]  # the Known_Private_Values, folded
    public_atoms: frozenset[str]   # the Public_Source_Atoms (lower case), added by `cli` from `publicsrc.privacy_of(--repo)`
def using(privacy: Privacy) -> ContextManager[Privacy]          # sets the active record for `h`, `pre`, `criterion`
```

The active record is a `contextvars.ContextVar`. `build_site` runs inside `using(plan.privacy)`, so `h`, `pre` and `criterion` take no extra argument and the pages stay unchanged. Outside `using`, the record is empty: a unit test that calls `h("x")` gets the wordlist, the Python words and the Generator_Atoms only.

One pass, no `re`. `redact` splits the text at LF, finds the credit lines (a line holds an atom `credit` or `credits` that is not wrapped as `<credits>`), then walks each line as alternating runs of spaces and chunks (a chunk is a maximal run of characters other than space and LF; a CR right before an LF is kept as part of the CR LF line break; TAB, a lone CR, VT and FF are characters of a chunk, not separators):

1. A chunk that holds a character outside printable ASCII and `— → ✓ ✗` (a control character such as TAB, CR, VT or FF, NBSP, any other non-ASCII character, U+FFFD) is replaced whole: by `<path>` when it holds `/`, `\` or `~`, by `<email>` when it holds an `@` after a letter, digit, `_`, `.`, `+`, `%` or `-`, and by `<redacted>` otherwise. This check comes first, so no character outside the set ever leaves in an accepted path.
2. Else a chunk that holds `/`, `\` or `~`: strip the leading `` " ' ` ( [ { < `` and the trailing `` " ' ` ) ] } > , ; : . ! ? ``, normalise the core (`\` to `/`, drop a leading `./`), cut it at the first `::` and the first `:` followed by a digit, and look the head up in `Privacy.tracked` (a head `a/<p>` or `b/<p>`, the prefixes of a git diff header, is looked up as `<p>`). The suffix must hold no `/`, `\`, `~` or `@` and only allowed atoms. A tracked head whose atoms hold no login atom passes whole. Anything else becomes `<path>`, the stripped edge characters kept.
3. Else a chunk with an `@` after a letter, digit, `_`, `.`, `+`, `%` or `-` becomes `<email>`. A chunk whose `@` follows none of them (`@decorator`, the `@@` of a hunk header) is no address and goes to step 4.
4. Else the chunk is read as atoms and punctuation. An atom is kept when `Privacy.allowed(atom)` is true and replaced by `<redacted>` otherwise. On a credit line (and the lines next to it) an atom with a digit is `<credits>` and a figure that `.` or `,` joins collapses to one `<credits>`. An atom `javascript` followed by `:` is `<redacted>`. A path core with `javascript:` in it, in any letter case, never passes as tracked (`_tracked` returns false before the `::` and `:digit` cut), so it is `<path>`; this closes `<b>/opt/xjavascript:alert(1)`. `data:` and `vbscript:` are not refused by the scan, so they get no rule. A credit line is one with an atom that holds `credit` in any case or a character outside the allowed set; a figure two lines away from it is not read as a credit (`credits`, blank line, `7301` keeps the `7301`), and the how page says so. The matcher is bounded: `allowed(atom)` refuses a login atom, then any hexadecimal token of 12 or more characters unless the record holds it as a digest, and every other atom must be a number, label, identifier, ISO joint or a listed word; there is no pattern, so no backtracking.

`allowed(atom)` is, in this order: false for a login atom (lower case); true for ASCII digits only; true for a digest (12, 40 or 64 lower-case hex characters); true for a member of `identifiers`, of the keywords, of `dir(builtins)`, of the pytest words of `allow.PYTEST_WORDS`, and of the Generator_Atoms (lower case); true for a member of `public_atoms` (the Public_Source_Atoms); true for a member of `_words.WORDS` (lower case). The tracked path atoms are added for the scan only (`scan_allowed`): a path passes the redaction as a whole, so the scan must accept its pieces.

Idempotence: the four tokens hold only the atoms `redacted`, `path`, `email` and `credits`, all Generator_Atoms, and the characters `<` and `>`; a second pass finds nothing to change. A token wrapped as `<credits>` is not a credit keyword, so a second pass marks the same credit lines. The collapse of a figure touches only digit atoms, which the first pass already removed.

Cost: every line is read once. A chunk is read at most three times (the scan for path characters, the character check, the atom walk), each read linear in the chunk, so the whole is linear in the text. There is no backtracking because there is no pattern. A test measures it (Property 17).

The vendored wordlist `_words.py` is generated once, by a script that is not part of the package, from the lower-case alphabetic words of the English text in `pydoc_data.topics` that occur at least twice and are 2 to 20 letters long. It is data: a `frozenset` built from one string constant. The Generator_Atoms are read once per process with `ast` from the string constants of the modules of `redrabbit.report` (and `maphtml`, `mapview`, `maptext`, `promisemap`), skipping docstrings, and cached. A Provider that is built later states its own fixed strings the same way; the Guard_Site_Builder is not built yet, so no guard text is allowed yet.

**Public sources (`publicsrc.py`).** Ordinary words of reviewer text, diffs and spec quotes are in no fixed string, so the Redaction also admits the atoms of text that the repository already publishes. `privacy_of(repo)` runs one read-only `git diff --unified=0 <empty tree> <PUBLIC_COMMIT> -- <PUBLIC_PATHS>` through `_guard.run_git` (every file is one added hunk, so one process reads all of them and no work-tree file is read), splits each file into chunks, skips the chunks that may carry something private (an `@`, a backslash, a home, AppData or OneDrive path, a drive letter) and the atoms that read as secrets, and returns a `Privacy` that holds only `public_atoms` and the digests of the `index` lines of the diffs. `cli` merges it into the record, so the same record reaches the build and the Output_Scan, and `allowed` asks `public_atoms` last, after the login, digest, hexadecimal-token, label, number and identifier checks. A missing commit, a refusal of the git helper or a fault gives an empty record. `publicsrc.py` is in the data modules of `generator`, so its own strings never become Generator_Atoms. The pin moves only in a reviewed commit, with the recorded vocabulary fixture `apps/livedrill/tests/redactioncheck/vocabulary-11a88d7.json` unchanged: the Generator_Atoms are not widened.

`privacyfile.py` holds the I/O of the Privacy_Sidecar and the derivation of the Login_Names. `login_names(strings)` normalises `\` to `/`, splits at `/`, and for each segment equal to `Users` or `home` (any letter case) takes the next segment, except `Public`, `Shared`, `Default` and `All Users`; the login atoms are the atoms of that segment, lower-cased. `known_private_values(strings)` keeps the strings that are absolute paths (a drive path, a UNC path or a path that starts with `/`), folded (see Requirement 15.14). `names_in(text)` (the `tokenize` reader, moved here from `tracked.py`, which imports it) is also what the command uses on the decoy lines of a spot round (committed blob text). Diff and patch text never widens `Tracked_List` or `Identifier_Set`: `privacy_of_harden` returns only the digests of the `base_commit`, `privacy_of_spot` reads the decoy lines and the blob path but not the rabbit lines, and no function reads a diff header, so the names that only a hardener's diff holds are `<redacted>` unless the drill sidecar lists them. `load_sidecar(record_path, record_sha256)` reads `<name>.<Run_Id>.privacy.json` if it exists and refuses (`InputError`, exit code 2) a sidecar that is not valid, not of format `rr-privacy/1` or not keyed to the record's sha256. `tracked.py` (outside the report package, because the report never runs git) writes the sidecar for the drill: `python -m redrabbit.tracked --repo <worktree> --record <drill-record.json>` runs `git ls-tree -r -z --name-only <base_commit>`, reads each tracked `.py` blob with `git show <base_commit>:<path>`, every git call through `_guard.run_git` (an argument list, a timeout, no repository config that starts a program) and refused for a repository that `_guard.reaches_network` names, because the drill target is hostile; reads NAMEs with `tokenize` (a file that stops early keeps the names read so far and is then read line by line), and writes the sidecar next to the record. `drillcmd.py` calls `tracked.sidecar_after_drill` (which wraps `tracked.write_sidecar`) once, after it has written the drill record (task 7.9), and a failure of that call is reported on standard error and does not fail the drill: the record stays valid and the report then builds with an empty Tracked_List.

Order: a string that the renderer normalises (a criterion text read by `text.criterion`, D24) is redacted as the original text, then normalised through the renderer, then redacted again, and only then escaped. The second pass catches private text that normalisation joins (a code span or a `**` delimiter that split it); the visible text is compared with its redaction as D24 says. A string that the renderer does not normalise is redacted and then escaped. The redaction has no pattern, so no input can make it backtrack: a long unterminated quote, a long run of slashes or a long run of digits is read once, like any other text.

Boundaries (Requirement 15.1, 15.2, 15.10): there is no list of characters that open a path. A control character (C0, DEL, C1) or U+FFFD in a chunk redacts the whole chunk, so a `/` that follows one is never read as a path start. A chunk that holds `/`, `\` or `~` is a path or `<path>`, whatever surrounds the slash: `//opt/x`, `///opt/x`, `https:///x`, `http:////x`, `//host/share`, a URL of any other scheme, a drive path, a UNC path and a lone `/` all become `<path>`. The trunk wording of 15.1 and 15.10 (the closing-tag exception, the one-segment rule, the typographic quote pairs, the U+200B defusing) is dropped with the pattern list: a `/` of `</b>` belongs to a chunk that is judged as a whole, and the allowlist adds no character to a URL.

### Text and the number ledger (`text.py`)

```python
def h(value: str) -> str                      # esc(redact(value)); the only caller of maphtml.esc
def pre(value: str, cls: str = "rr-pre") -> str     # '<pre class="...">' + h(value) + '</pre>'
def criterion(value: str) -> str              # a criterion text: **strong** and `code` as markup, each fragment through h
class NumberLedger:
    def count(self, n: int, source: str) -> str       # returns str(n) and records (n, source)
    def entries(self) -> tuple[tuple[int, str], ...]
```

`visible_text(value)` is `redact(value)` and nothing else (Requirement 13.8); `h` is `maphtml.esc(visible_text(value))`. There is no normalisation pass and no second redaction before or after. A control character other than LF is a white-space separator or a character outside the set, so it is already handled by `redact`; `esc` turns what is left (a TAB, CR, VT or FF that `redact` kept as white space) into U+FFFD or LF.

`h`, `pre` and `criterion` are the only functions that put a record string into markup. `cells.py`, the page modules and the providers call them, and call nothing else on a string. A scan test (`test_report_imports.py`) greps the package for `esc(` and `html.escape` and fails on any use outside `text.py`.

`criterion(value)` (Requirement 6.10, D24) runs in four steps. (1) `redact` runs on the whole text. (2) Code spans are read first, as CommonMark does: a run of n backticks opens a span that the next run of exactly n backticks closes; a run with no partner is text; inside a span a line break reads as a space, one leading and one trailing space are dropped when both are there and the span is not only spaces, and nothing is read as Markdown (`` `2**(k-1)` `` keeps its stars). (3) Outside code spans each `**` is a delimiter: it opens strong text when the character after it is not white space, and it closes the nearest open one when the character before it is not white space and the strong text is not empty; a code span counts as a character that is not white space, so `` **`fn`** `` is strong code. A delimiter that does neither, and an opener that is never closed, is text, so `**unclosed`, `a ** b` and `****` stay as they are; nested strong text is kept. A single `*`, `_`, a link, an image, a heading, a list and raw HTML are text. (4) The fragments (the text runs and the code contents) are the visible text. When that visible text, or one fragment, would change under `redact`, a delimiter has split private text out of step 1 (`**C:**\Users\x`, `a**@**b.co`), and the result is `h(visible text)` with no markup. Otherwise the result is `h(fragment)` for each text run, `<code>` + `h(content)` + `</code>` for each span and fixed `<strong>` and `</strong>` tags; the tags carry no attribute. A text with no `*` and no backtick gives exactly `h(value)`.

### Tokens and layout (`tokens.py`, `layout.py`)

`tokens.py` is the one place for values. The concrete values below meet the contrast rule (ratios from `maphtml.contrast_ratio`) and are the starting point of the Sat 28 pass.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--rr-bg` | `#ffffff` | `#161616` | page background |
| `--rr-fg` | `#1a1a1a` | `#ececec` | body text (17.4 light, 15.3 dark on bg) |
| `--rr-muted` | `#4a4a4a` | `#b4b4b4` | secondary text (8.9, 8.7) |
| `--rr-surface` | `#f4f4f4` | `#232323` | neutral cell, code block |
| `--rr-border` | `#767676` | `#8a8a8a` | borders (4.5, 5.2 on bg) |
| `--rr-accent` | `#b42318` | `#ff8a7a` | ESCAPED text and left border (6.6, 7.9 on bg; 6.0, 6.9 on surface) |
| `--rr-accent-bg` | `#fde8e4` | `#3d1814` | ESCAPED cell background |
| `--rr-accent-fg` | `#6b0f08` | `#ffd9d3` | text on the ESCAPED cell (10.5, 12.0) |
| `--rr-link` | `#0b5cad` | `#8ab4f8` | links (6.7, 8.6) |
| `--rr-space-1` to `--rr-space-5` | `0.25rem` `0.5rem` `1rem` `1.5rem` `2.5rem` | same | spacing steps |
| `--rr-text-0` to `--rr-text-4` | `0.875rem` `1rem` `1.25rem` `1.625rem` `2.125rem` | same | type scale |
| `--rr-measure` | `46rem` | same | text column width |
| `--rr-font` | system stack | same | `system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif` |
| `--rr-mono` | system stack | same | `ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace` |

```python
PAIRS: tuple[tuple[str, str, float], ...]     # (text token, background token, minimum ratio)
def css_variables() -> str                    # ":root{...} @media (prefers-color-scheme: dark){:root{...}}"
def resolve(scheme: str, token: str) -> str   # for the contrast test
```

`PAIRS` lists `fg/bg`, `muted/bg`, `fg/surface`, `fg/accent-bg` (the colour `.rr-evidence` inherits inside `.rr-cell--escaped`), `muted/surface`, `accent/bg`, `accent/surface`, `accent-fg/accent-bg`, `link/bg`, `link/surface` at 4.5, and `border/bg` at 3.0.

`layout.py` holds `stylesheet()`, the concatenation of `css_variables()` and the rules. The rules use `var(--rr-...)` for every colour, size and space. They hold the classes `rr-table`, `rr-cell`, `rr-cell--escaped`, `rr-cell--neutral`, `rr-label`, `rr-pre`, `rr-evidence`, `rr-card`, `rr-nav`, the focus outline, `.rr-label` (visually hidden on a wide viewport, a block above the cell content below `40em`), the stacked table below `40em`, `.rr-pre { overflow-x: auto }`, and `code { font-family: var(--rr-mono) }` for the code spans of a criterion. No rule uses `attr()`. There is no `@font-face`, no `@import`, no `url(`, no animation.

### The shell (`shell.py`)

```python
@dataclass(frozen=True)
class Page:
    name: str                 # file name, e.g. "map-1.html"
    title: str                # already h()-escaped text
    body: str                 # markup built by the page modules
    script: str | None = None # the one inline script, spot page only

def link(base_url: str, name: str, fragment: str = "") -> str
def render(page: Page, nav: Sequence[NavItem], base_url: str) -> str
```

`render` writes: doctype, `<html lang="en">`, `<head>` with `<meta charset>`, `<meta name="color-scheme" content="light dark">`, `<meta name="viewport" content="width=device-width, initial-scale=1">`, the CSP, `<title>`, and `<link rel="stylesheet" href="...rr.css">`. The body is `<header>` (site title as text, `<nav>` with the links to every Page), `<main>` with the Page body, and `<footer>` with the line that says the page is built from records and links to `how.html`. Exactly one `<h1>` comes from the page body, never from the shell. Heading levels run `h1`, `h2`, `h3`.

The CSP string is built in one function. Without a script the page has no `script-src`, so `default-src 'none'` blocks every script. On the spot Page the renderer writes `<script>`, then `SPOT_SCRIPT`, then `</script>` by concatenation, with no newline or indentation added, and takes the `sha256-` source from `SPOT_SCRIPT.encode("utf-8")` (D22). `SPOT_SCRIPT` holds no `</script` sequence.

### Drill pages (`cells.py`, `drillpage.py`, `index.py`)

`drillpage.build(view: MapView, record: DrillRecord, n: int, ledger) -> Page` writes:

1. `<h1>` Promise map, then a definition list with the header fields of the Map_View (spec folder, commit, started). The reviewer lines of the Map_View (agent name, config path, model, trusted tools) are never read; the list holds the fixed text `reviewer settings are not published` in their place.
2. The legend: one line for each Cell_Word that the Map_View uses on this page.
3. `<table class="rr-table">`. The head row holds `ID`, `Criterion` and one `<th>` per gate. Each row is `<tr id="row-r">` with `<th scope="row">` (criterion id) and a text cell (criterion text through `text.criterion`; the row's `not_tested` text when present), and one `<td id="cell-r-c" class="rr-cell rr-cell--escaped|neutral">` that starts with `<span class="rr-label">gate</span>`, an escaped text node (no `data-label`) per gate.
4. A cell with no rabbit holds the Cell_Word as text. A cell with rabbits holds `<details><summary>Cell_Word</summary>` and one Evidence_Block per rabbit.
5. The gate lines as a list: gate, rating, caught, escaped, did not run, in the words of `maphtml`.

The class of a cell is `rr-cell--escaped` when `cell.escaped > 0` and `rr-cell--neutral` otherwise. This reads one number from the Map_View and decides nothing else.

Evidence_Block (`cells.evidence`):

```
<div class="rr-evidence">
  <h3>rabbit id</h3>
  <p class="rr-k">Clause it breaks</p>   <blockquote>criterion text</blockquote>
  <p class="rr-k">Bug shape</p>          <p>claim</p>            (situation, when not empty)
  <p class="rr-k">Diff</p>               <pre class="rr-pre">patch</pre>
  <p class="rr-k">Gate answers</p>       one <div class="rr-answer"> per gate answer
</div>
```

An answer prints gate, seed, verdict word, reason, reply form and line (when the view has them), and the two excerpts in `<pre>`. The seed prints `none` when the Map_View's seed is `None`, as `maphtml` does. The `situation` is read from the Drill_Record by rabbit id (a raw field, no judgement). The "clause it breaks" is the row's criterion text, shown through `text.criterion` like the row, so a rabbit that sits in the `(not in spec)` row shows `(not in spec)`. Every page that shows a criterion text (the spot reveal and the hardener page included) shows it through `text.criterion`.

`index.build(cards, title, ledger)`. A `Card` is `(kind, heading, rows, link_name)` where `rows` is an ordered list of `(label, value)` pairs, already escaped. The card of a drill: Spec, Base commit, Date, Run id, Gates, then one line per gate: `<gate>: <rating> - caught n, escaped n, did not run n`. The gates are `MapView.columns` in order, and each line is the entry of `MapView.gate_lines` for that gate. The card never calls `promisemap.gate_ratings` and computes no rating or count. The date is `started_at[:10]` when it matches `\d{4}-\d{2}-\d{2}` and the whole text otherwise.

### The hardener reader and page (`hardenread.py`, `hardenpage.py`)

```python
@dataclass(frozen=True)
class ProofView:   name: str; result: str; reason: str
@dataclass(frozen=True)
class FreshRunView: arm: str; seed: int; verdict: str; reason: str
@dataclass(frozen=True)
class FreshView:   rabbit_id: str; bug_shape: str; quote: str; diff: str; accepted: bool; applied: bool; runs: tuple[FreshRunView, ...]
@dataclass(frozen=True)
class HoleView:
    promise_id: str; position: int; selected: bool; state: str; failing_proof: str | None; reason: str
    proofs: tuple[ProofView, ...]; diff_path: str | None; diff_sha256: str | None; fresh: tuple[FreshView, ...]
@dataclass(frozen=True)
class HardenView:
    version: str; spec_folder: str; base_commit: str; record_sha256: str; started_at: str; ended_at: str
    holes: tuple[HoleView, ...]

def load_harden(data: bytes) -> HardenView      # raises HardenError(path, message)
```

`load_harden` checks the keys of the table and nothing else. It never reads `repo`, `planter_out`, `record_file`, `usage`, `session`, `isolation`, `guard_refusals`, `escapes`, `kiro_cli_prefix` or `remote_snapshot`. Its checks: version `"1"`, `state` in the three words, `promises` is a list, a repeated `promise_id`, each of `proofs.base|escape|fresh|collateral` has `result` and `reason`, `diff` is null or has a 64-hex `sha256`. A CLOSED promise with a non-`passed` proof raises `HardenError` (Requirement 8.9).

`hardenpage.build(view, diff_text_by_promise, drill_link, ...)`:

- one `<section>` per hole with `id="hole-<position>"`, `<h2>` promise id and the state word. The state word is the record's text.
- a `NOT CLOSED` hole shows the `failing_proof` and the `reason`.
- the four proofs in a definition list.
- the computed test diff as `<pre class="rr-pre">`, shown only when the file beside the record exists and its sha256 equals `diff_sha256`. Otherwise the fixed sentence of Requirement 8.5.
- each fresh rabbit: bug shape, quote, diff, and the verdict of each run.
- the back-links of Requirement 8.7: `<a href="map-<n>.html#cell-<r>-<c>">`, one per escaped cell of an `examples` or `full` column of the promise's row, and one to `#row-<r>`. The row number is found by criterion id in the Map_View of the matching drill. When no drill matches: the sentence of Requirement 8.8.
- the fixed note that CLOSED means machine-proved and that a person has not signed off.

### The spot page (`spot.py`, `gitblob.py`, `spotpage.py`)

```python
@dataclass(frozen=True)
class Hunk:      old_start: int; old_len: int; new_start: int; new_len: int; lines: tuple[tuple[str, str], ...]   # (" ", "+", "-") and text
@dataclass(frozen=True)
class FilePatch: path: str; hunks: tuple[Hunk, ...]
@dataclass(frozen=True)
class Round:     rabbit_id: str; path: str; rabbit_lines: tuple[str, ...]; decoy_lines: tuple[str, ...]; rabbit_is_a: bool

def parse_patch(patch: str) -> tuple[FilePatch, ...]
def build_round(rabbit_id: str, patch: str, read_blob: Callable[[str], str | None]) -> Round | Skip
def read_blob(repo: Path, base_commit: str, path: str) -> str | None
```

`parse_patch` reads `diff --git`, `---`, `+++` and `@@ -a,b +c,d @@` lines, skips `/dev/null` sides (new and deleted files), binary patches and the `\ No newline` marker, and returns each file with its hunks. A patch that does not parse gives `Skip("patch not readable")`.

`build_round` (pure given `read_blob`):

1. The first file whose path is a plain relative path (no `..`, no leading `/`, no NUL, no drive letter) and the first hunk of it with `3 <= len(after) <= 40` and at least one `+` line. `after` is the lines tagged ` ` and `+`, without the mark. No such hunk gives `Skip("no hunk of 3 to 40 lines")`.
2. `blob = read_blob(path)`. `None` gives `Skip("source file not readable")`. The blob text is split on `\n`, and a trailing `\r` is removed from each line.
3. Forbidden ranges: for every hunk of the file's patch, the old-side lines `old_start - 1` to `old_start - 1 + old_len - 1`.
4. Candidates: every start index `s` with `s + L <= len(blob)`, `L = len(after)`, whose window overlaps no forbidden range, whose first line is not blank, and that holds at least `ceil(L / 2)` non-blank lines. None gives `Skip("no unchanged hunk of the same size")`.
5. `idx = int(sha256(f"decoy:{rabbit_id}:{path}").hexdigest(), 16) % len(candidates)`. The decoy is `blob[s:s+L]` for the `idx`-th candidate in ascending order.
6. `rabbit_is_a = int(sha256(f"order:{rabbit_id}").hexdigest()[:2], 16) % 2 == 0`.

`gitblob.read_blob` runs `["git", "-C", str(repo), "show", f"{base_commit}:{path}"]` with `encoding="utf-8", errors="replace"`, `timeout=30`, no `shell`, and returns `None` on a non-zero exit, a timeout, an `OSError` or output above 2 000 000 characters. It is the only subprocess call of the package.

The page: `<h1>`, a fixed paragraph that explains the game, then one `<section id="round-k">` per round with the question, `<pre>` for option A and option B (each line numbered by its position in the block, so the line numbers carry no file information), and a `<details class="rr-reveal">` that names the answer (`Option A` or `Option B`), the rabbit's diff, the claim, the criterion id and text, and one line per gate with the verdict word from the Map_View cells of the rabbit's row (`AnswerView.verdict` per gate, as the map shows it). In the rendered state (the reveal closed), the round shows none of those strings: its visible text is the question, the two code blocks, and the reveal summary. The static markup of the reveal holds them, so source inspection can read them. The round ids (`round-k`), the option ids (`option-a`, `option-b`), the file path label (the same for both options), the option order of the markup and the summary text do not encode which option is the rabbit. The round ids are `round-1`, `round-2` and so on.

`SPOT_SCRIPT` is one constant of at most 1000 bytes. It finds each `.rr-reveal`, adds a start button before it, and on click counts ten seconds in an `<output>` element and then sets the `open` attribute of that reveal. It reads no storage, makes no request, uses no `eval`, `innerHTML`, `document.write` or `location`, and holds no URL. `script_hash()` returns `sha256-<base64>` of its exact bytes. Without scripts the page is complete: the reader opens the reveal by hand. The renderer emits the script as in D22: byte for byte, between `<script>` and `</script>`, and the CSP `script-src` hash is computed from those bytes.

### The how page (`howpage.py`)

Sections: how to rebuild (the rebuild command of Requirement 12.6, below); the sources (a table of kind, Run_Id, sha256, location); for each kind of record a fixed, non-runnable summary of what the record is (no `commands`, no `kiro_cli_prefix` and no engine command is read into any page); the versions; the Kiro features and the README link; the privacy note with the three tokens; the files of the Site with their sha256 (taken from the manifest, except `how.html`, which cannot hold its own hash).

The rebuild command (D25) is one PowerShell line, and the page names PowerShell: `python -m redrabbit.report` (or `python -m guarddrill.report` when a guard record is given), `--out docs`, then `--drill`, `--harden` and `--guard` with the `location` of each Source_Record in argument order, then `--title` when the title is not `Red Rabbit report`, `--base-url` when it is not empty and `--repo-url` when it is given. `howpage.powershell_literal` writes each value in single quotes and doubles each character that PowerShell reads as a single quote (`'`, `‘`, `’`, `‚`, `‛`); inside single quotes PowerShell expands nothing, so `$`, a backtick, `;`, `&` and `|` are text. `howpage.shown_exactly` says whether a value can be shown: printable ASCII, unchanged by `redact`, with no `"` and no `\` (Windows PowerShell does not pass them to a program unchanged), no `<` or `>` (they mark a placeholder) and no leading `-` (the command would read a flag). A Source_Record held outside the repository and a value that cannot be shown become a placeholder: `<drill-n>`, `<harden-n>` or `<guard-n>` with n the position among the arguments of that kind (through the NumberLedger), `<title>`, `<base-url>` (a base URL other than `/` is always one, because it reads as a path) and `<repo-url>` (always one, because a web address is defused in text). When the line holds no placeholder the page says it rebuilds the site with the options it was built with; when it holds one, the page calls it a template, lists each placeholder with what replaces it (the path of the reader's copy of an outside record and the hash that copy must have; the start of every link for `<base-url>`; the start of the README link for `<repo-url>`), and never calls it the exact command. If `redact` would change the whole line where it changes no single value, every value is a placeholder. The page shows the line twice, without and with `--check`.

### Build, manifest and scan (`build.py`, `scan.py`, `outdir.py`)

```python
@dataclass(frozen=True)
class SiteFiles:   files: Mapping[str, bytes]          # name -> UTF-8 bytes, sorted by name

def build_site(plan: SitePlan) -> SiteFiles
def violations(files: Mapping[str, bytes], repo_url: str | None = None, *, base_url: str | None = None) -> list[Violation]   # scan.py
def check_out_folder(out: Path) -> OutFolderState                    # outdir.py, raises InputError
def write_site(out: Path, files: SiteFiles, state: OutFolderState) -> list[str]
def compare_site(out: Path, files: SiteFiles) -> list[str]
```

`build_site` builds the Pages, the Stylesheet, `.nojekyll`, and then `rr-site.json`. The manifest is `json.dumps(..., sort_keys=True, indent=2, ensure_ascii=False) + "\n"`:

```
{ "files": [ {"bytes": n, "name": "...", "sha256": "..."}, ... ],      # every file but rr-site.json, by name
  "format": "rr-site/1",
  "sources": [ {"kind": "drill", "location": "...", "run_id": "...", "sha256": "..."}, ... ] }
```

Each `sources` entry comes from a `SourceInfo` that `build_site` checks first: the kind is `drill` for a `--drill` record and `guard` for a provider, the sha256 is 64 lower-case hexadecimal characters and the Run_Id is its first 12, so no private text can hide in those fields; any other value raises `ValueError` (exit code 1). The digests stay those of the input bytes. The `location` is written as `redact(location)`: redacted as text before `json.dumps`, because JSON is not HTML and the escaping of the Pages does not apply to it (Requirement 15.7). A location is unchanged only when the Tracked_List or the build holds it as a path of the repository (the build adds the repo-relative location of each Source_Record to the tracked set), so `apps/line/acceptance-sample-b/drill-record.json` is unchanged; `marker@example.invalid/drill.json` becomes `<path>`, and `/` or `/\u200b` becomes `<path>`.

A provider is of kind `guard` (no other provider kind exists; the Provider protocol is the Guard_Site_Builder's way in, not a plugin point). `build_site` reads its cards first: each card is of kind `guard` and names a page `guard-<n>.html` (`n` a positive integer without a leading zero) that no other card, provider or Site page holds. After the shared pages are rendered, the pages that the provider emits must be exactly the pages that its own cards announced, one to one: a page that no card of the same provider announced (also one that another provider announced), a card whose page is not emitted, and a page that is not text raise `ValueError` (exit code 1) before anything is written (Requirement 1.13).

`how.html` is built before the manifest and lists the manifest's file hashes except its own, so the build has one pass: build every Page except `how.html`, hash them, build `how.html` with those hashes, then build the manifest with `how.html`'s hash.

Output_Scan (`violations`) reports, with the file name and the construct: `<script` other than the one inline script of the spot Page (compared with `SPOT_SCRIPT` byte for byte); `http://` and `https://` other than `Repo_Url`; `file://`; the two privacy assertions below on the decoded text of a Page (text nodes, comments and `<style>` bodies, after `html.parser` has decoded the character references, so `&#67;:\Users\x` is `C:\Users\x`) and on every decoded attribute name and value of a Page, with three exemptions that hold only for the `href` of their own element: an `<a href>` that is `shell.link(<Base_Url>, <page>)` or `shell.link(<Base_Url>, <page>, <id>)` for a Page of the Site with a generated name and an id that this Page holds, the `href` of the exact Stylesheet link, and the `href` of the one README anchor of `how.html`; any other `href` (an unrelated prefix, a page name that the Site does not hold, an id that the Page lacks, a link on another element) and every other attribute of the same element (a `title`, an `aria-label`) are read by both assertions; a Known_Private_Value in the raw text of every file, and both assertions on the whole text of the Stylesheet and `.nojekyll`; the Base_Url of these exemptions is the `base_url` that the caller gives (the command passes its validated `--base-url`, so pages that use another prefix are refused); a direct call without it reads the prefix that the Stylesheet links of all Pages use when they all use one valid prefix, and the empty prefix otherwise, and a given value that is not a valid Base_Url exempts no link; in the manifest `rr-site.json`, read as JSON with every object kept as its list of pairs (so a repeated key hides no value), every key and every string value after its escapes are decoded (`\u0040` is `@`, `\/` is `/`) is checked by both assertions and for `http://`, `https://`, `file://`, `javascript:` and `<script`, a manifest that does not parse is the violation `invalid json` and its raw text is then checked by both assertions, and the README exception never applies; `javascript:`; any element of `iframe, object, embed, img, form, base, meta http-equiv=refresh`; a `<link>` other than exactly `rel="stylesheet"` with the `href` `<Base_Url>rr.css`; any attribute `on...=`, `style=` or `data-*` inside a tag; a `@import`, `@font-face`, `url(` or `attr(` in the Stylesheet; a colour literal in a Page; and a byte order mark or a CR in any file. A Page is read with the standard-library `html.parser.HTMLParser` (`convert_charrefs=True`), not split with a regular expression: the tokenizer yields each start tag with its attributes, each text node, each comment and the body of each `<style>`, so a `>` inside a quoted attribute value does not end a tag and an entity in a value is decoded before the check. The element and attribute checks run on those tokens (`on...=`, `style=` and `data-*` are attribute names, the forbidden elements are start-tag names, and a `<link>` must carry exactly `rel="stylesheet"` and the `href` `<Base_Url>rr.css`). `<script` is searched, case-insensitively, in the whole text of every file after the one allowed spot script has been removed. `http://`, `https://`, `file://` and `javascript:` are searched, case-insensitively, in the whole text of every file and again in the decoded text nodes, comments and attribute values, where the characters that a browser drops from a URL (tab, line feed, carriage return, NUL, and leading white space) are first removed from an attribute value. The one `https://` that may appear is the `href` of the README anchor of `how.html`: an `<a>` whose only attribute is the `href` that `shell.readme_url` builds from a valid Repo_Url, once per Site. A declaration other than `<!DOCTYPE html>`, a processing instruction and a file that is not valid UTF-8 are violations as well. This wording adds detail to the list above and relaxes none of it.

**The privacy part of the Output_Scan** (Requirement 15.8) is two assertions in `scan.py` that share no code with `redact` except the character sets, the atom lexer and the `allowed` rules of `allow.py`. (a) `unlisted text`: for every decoded text of a file (the text nodes and comments of a Page, its `<style>` bodies, every decoded attribute name and value, every JSON key and string, and the whole text of the Stylesheet and `.nojekyll`) the scan walks the characters once and reports a character outside printable ASCII, white space, `— → ✓ ✗` and U+FFFD, and walks the atoms and reports an atom that `scan_allowed` refuses. The `href` exemptions and the `'sha256-...'` source of the Content-Security-Policy are skipped before the walk. (b) `private value`: for each file, its raw text and each decoded text is folded (lower case, `\` to `/`, repeated `/` collapsed) and searched for each Known_Private_Value, and its atoms are compared with each login atom. Neither assertion prints the value. There is no `re` in `scan.py`; the colour literals are found with a small scanner (`#` followed by 3 to 8 hexadecimal characters that no letter, digit, `_` or `-` follows, and the names `rgb`, `rgba`, `hsl`, `hsla` followed by `(`), and `_is_colour_attribute` is gone: every attribute but `aria-label`, `title` and `alt` is read for a colour (Requirement 14.9). The `_ROOT_LOCATION` pattern of `build.py` is gone as well: a location that `redact` returns and that holds only `/` or `\` characters is replaced by `<path>` in a final loop-free check, whatever the string held before.

`outdir.check_out_folder`: resolves the path, finds the work tree root by walking up for `.git` (nothing starts a process), accepts a folder outside every working tree, accepts `<root>/docs` inside one, refuses everything else (Requirement 3), and, before any write or delete, validates the previous `rr-site.json` if it exists. The validation is strict: the JSON must match the manifest schema exactly (`format` equal to `rr-site/1`, `files` a list of `{bytes: int, name: str, sha256: 64 hex}`, `sources` a list, no other key). Each listed name must match one of the generated flat names (`index.html`, `map-<n>.html`, `harden-<n>.html`, `guard-<n>.html`, `spot.html`, `how.html`, `rr.css`, `.nojekyll`, with `<n>` a positive integer without a leading zero), must hold no `/`, `\\`, `:`, NUL, `..` segment, drive form or UNC form, and must resolve (symlinks and reparse points followed) to an immediate child of the resolved Out_Folder. A manifest that fails the schema or lists a name that fails these checks exits with code 2, with nothing written or deleted, and the message names the offending name. The function returns the state: the set of validated names, whether a manifest was there, the observation of the manifest whose bytes it validated (read once through a handle opened without following a link, and those bytes are the ones parsed), and the identity `(st_dev, st_ino)` from `os.lstat` of the Out_Folder, or of its nearest existing parent folder when the Out_Folder does not exist yet (D26). `preflight`, `write_site` and `compare_site` first check every name of the new `SiteFiles` against the same flat names (`check_site_names`), before any path is joined, so a name with a separator, `..`, a drive or UNC form or any other name refuses with code 2 and nothing touched (Requirement 3.14); `write_site` also refuses a `SiteFiles` without `rr-site.json`. `preflight` returns the prepared state of D26, and `write_site` raises `ValueError` for a state that `preflight` did not prepare (a caller that skipped it, or prepared it for other files) instead of looking again and adopting what it finds. `write_site` writes the new files through staging files and its own `os.replace` (see below), then deletes each previously listed file that the new Site lacks, then writes `rr-site.json`. A file name that exists and is not in the previous manifest refuses before the first write. Before the first write, `check_out_folder` and `preflight` also read the attributes of the Out_Folder and of every path that the run would write or delete with `os.lstat`; a symbolic link, or a Windows reparse point (`st_file_attributes & 0x400`, which covers a junction), exits with code 2 with nothing written or deleted.

With `--check` the preflight is read-only (`preflight(..., check=True)`): it refuses a bad name and a link or reparse point, as a run does, and treats a foreign file, a folder and a missing file at a Site name, the manifest included, as differences for `compare_site` to report (Requirement 1.14). A malformed previous manifest and an Out_Folder that a run may not use still refuse in `check_out_folder`. `--check` writes and repairs nothing.

`write_site` and what the run owns (Requirement 3.15 to 3.17). When the Out_Folder did not exist at the check, `write_site` checks the pinned parent, creates the Out_Folder and pins the new folder. `preflight` observes each file that the run may write or delete and `rr-site.json` once, with `outdir._observe`: `os.lstat` first (a missing path is `ABSENT`; a link, a reparse point, a non-regular file or a zero device or file number is refused as uncertain, and no byte is read), then the object is opened without following a link, `fstat` must agree with `lstat` on identity and size, its bytes are hashed through that handle up to the observed size (a longer or shorter file is uncertain), hashed once more through the same handle (two passes that must agree), and the handle and the path are read again (identity, size, modification time). On Linux the open is `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` (a FIFO does not block it and is refused by `fstat`). Windows has no `O_NOFOLLOW`: the open is `CreateFileW(GENERIC_READ, share read, write and delete, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS)` with a null security descriptor (not inheritable), whose handle `msvcrt.open_osfhandle` turns into a descriptor that owns it (the handle is closed if that conversion fails, the descriptor if `os.fdopen` fails); a link or junction is opened as itself and refused by its attributes. A `Seen` is equal to another only for the same device and file number, size and sha256, so a new inode with the same bytes and an edit in place that kept the identity and the length both differ. The state also holds the observation of the manifest that `check_out_folder` parsed; `preflight` refuses a manifest that is not that one (exit code 2) and never adopts it. `write_site` keeps these observations as what it expects, and updates the expectation of a name only after it checked its own change.

For each file, `write_site` checks the Out_Folder (the pinned identity, no link, the same resolved path), makes a staging file `.rr-stage-<random>.tmp` of its own with `outfiles.write_text_file` (which only prepares it: its own replace has the staging name as its target) and observes it, then observes the target, then the staging file again, checks the folder again, and makes the final `os.replace(staging, target)` itself; a busy file is retried a bounded number of times (three), and every retry repeats the checks, so a replacement between two tries stops the run. A target that is not exactly what was observed (another object, other bytes, a file that disappeared, a file that appeared where none was seen, a link, a folder, an unreadable or unknown identity) stops the run with `WriteError` (exit code 1) and is not overwritten or recreated. A stale file is deleted by the same rule, one check before its `os.unlink`; one that is gone is a refusal when it was a file at the preflight. After a replace the run checks the folder and observes the target: it must be the staging file that was made (the same identity and bytes). A replaced Out_Folder therefore receives no further write.

A failed write or delete (Requirement 3.16) takes back the files that this run created: names that were absent at the preflight, with the observation of the staging file that became the file. Ownership for rollback is kept apart from the names that a manifest lists: a listed name that was absent at the preflight and is created by the run is taken back, a listed file that existed is not. Before each delete the folder is checked again, then the path is observed as above and deleted only when it equals what the run wrote; a file that was replaced, edited, swapped while it was read, unreadable or unknown is left. A staging file is deleted only while it is the one that the run made, and is left, and named, otherwise. `WriteError` holds `written` (outputs this run replaced and left), `removed` (stale files deleted), `rolled_back` (new files taken back) and `left_new` (new files and staging files that could not be taken back); the command prints `written` on standard output and the other names on standard error. A retry after a failed run then meets no file of that run in the way.

The limit (Requirement 3.17): the last check of a step is followed by one system call (the final `os.replace`, or `os.unlink`), and another process that can write to the parent folder could still swap the Out_Folder or a target inside that window. Python offers no rename or delete relative to an open folder handle on Windows (`dir_fd` is POSIX only) and no compare-and-replace on any platform, so the window is not closed, and a modification time does not always move for a quick edit, so two hash passes only narrow the same window. The checks after each write stop the run, and a file that such a swap redirected is reported in `left_new` and never deleted afterwards. A run that is killed takes nothing back; the next run refuses its new files as foreign (Requirement 3.6) until a person removes them.

### The guard pages (`guardview.py`, `guardpage.py`, `provider.py`, `cli.py`)

```python
@dataclass(frozen=True)
class CaseView:    family: str; kind: str; action: str; cli: str; ide: str; decided_by: str; source: str; row: str; decided_by_ide: str | None
@dataclass(frozen=True)
class CellGuard:   words: tuple[tuple[str, int], ...]; cases: tuple[CaseView, ...]
@dataclass(frozen=True)
class RuleRow:     label: str; layer: str; what: str; cells: tuple[CellGuard | None, ...]
@dataclass(frozen=True)
class LayerLine:   layer: str; counts: tuple[tuple[str, int], ...]; rating: str; evidence: str
@dataclass(frozen=True)
class GuardView:
    label: str; started_at: str; head12: str; platform: str; isolation: str
    ide_confirmed: bool; columns: tuple[str, ...]; rows: tuple[RuleRow, ...]
    layers: tuple[LayerLine, ...]; differing: tuple[CaseView, ...]; ran_layers: tuple[str, ...]

def build_guard_view(record: GuardRecord, label: str) -> GuardView
```

`build_guard_view` walks `guardmap._contributions(record)` once. For each contribution `(entry, rule_id, cli, ide)` whose Rule exists, it adds a `CaseView` to the cell of `(rule position, entry.family)`. The cell's words are the Outcome counts in the order of `_CELL_LETTERS` for a family other than `control`, and of `_CTL_LETTERS` for `control`, each as `(word, count)` for a non-zero count. The `action` is fixed wording chosen by the recorded family and kind (`ACTIONS`, a neutral sentence when either is outside `guardmap.COLUMNS` families and the catalogue kinds, or when exactly one of them is `control`); the engine rabbit's `claim` is not read. `family`, `kind` and `source` are shown as recorded when they are values of the native vocabularies and as a fixed neutral word otherwise, and each Rule row's `what` is the `event` of a workspace hook, the `capability` of a permission rule or the `hook_name` of a git hook when it is a recognised value, `-` when the Rule has none, and a fixed neutral word otherwise. `decided_by` and `decided_by_ide` are the layer of the first contribution of the entry (the primary, then each `also`, in recorded order) whose word under the CLI or the IDE reading is HELD, LET THROUGH, ALLOWED or BLOCKED and whose Rule is a discovered Rule, and `No decision recorded` when there is none or when the entry is a deliberate probe; no Outcome is recomputed. A layer line counts the CLI Outcome words over the contributions of its Rules, and the rating is `gate_rating(layer, ["CAUGHT"]*held + ["ESCAPED"]*let_through).rating or "NOT RATED"` (the same call that `ratings.py` makes). `ran_layers` holds, in the order of `LAYERS`, each discovered layer that has a contribution with a recorded word other than DID NOT RUN under either reading: a gate answered, even when no Rule decided. A discovery row, a gate name, a source label or a binder refusal (which records DID NOT RUN) is no evidence of a run. A layer line's `evidence` says, in fixed words, what that evidence is: `a rule of this layer decided` when a case names the layer in `decided_by` or `decided_by_ide`; `probe answers only (the guard configuration was removed on purpose or absent), and no rule of this layer decided` when every gate answer of the layer is a deliberate probe or ran with the configuration absent (the entry's `deliberate_probe`, or `deliberate_probe` true or `config_available` false in the `layer_evidence` of a matching engine answer); `a gate answered, and no rule of this layer decided` otherwise; and `none recorded` for a layer that did not run. `differing` holds the cases whose `cli` differs from `ide`; WHEN `ide_confirmed` is false the page labels the IDE reading `per documentation, not confirmed`. The `isolation` line is the `backend` and the `self_test` result (fixed words from the record); no reason text is read.

Pinned by the tests and stated here (Requirements 10.13 to 10.18): a contribution whose Rule is not discovered is skipped before anything is counted; the layer tally counts the CLI word of every other contribution, and a cell takes a case only for a family in `COLUMNS`. A cell lists the words of its letter table first and then any other recorded word in sorted order, the sort taking the other words in the order the cell first recorded them. The decider reads the primary contribution and then each `also`, and a nested `layer_evidence` value vetoes the credit as Requirement 10.15 says. The `differing` list is ordered by `(position, contribution index)`. The module imports no `os`, `subprocess`, `socket` or `urllib`, and `redrabbit.promisemap` only for `gate_rating`.

`row.label` is `R%02d` of the Rule `position`, as `guardmap._label` does. `what` is `event`, `capability` or `hook_name`, whichever the Rule holds, or `-`.

The guard Page has the structure, shell and classes of the map Page: the `rr-lede` sentence and the `rr-meta` strip (start time through `drillpage.started_time`, HEAD as `rr-hash`, platform, isolation, IDE reading); "Verdict by layer", one `rr-gate` card per layer line (the rating form of `drillpage.RATING_FORM`, `rr-rating`, the six counts in `rr-tallies`, LET THROUGH strong when above zero, and the execution evidence line), linking to the first LET THROUGH cell of the layer; the fixed note of the readings; `<h2 id="map">` and a `<div class="rr-map rr-map--guard">` holding `<table class="rr-table">` with `row-<r>` and `cell-<r>-<c>` ids, a Rule `<th>`, a layer cell (layer and event, capability or hook name) and one cell per family; a non-empty cell is a `<details class="rr-verdict ...">` whose summary `cell-<r>-<c>-evidence` is an `rr-pill` with the words and whose `rr-drawer` holds the cases as a full-width row, an empty cell a quiet `-`; the pill form follows the words (accent only for LET THROUGH, through `rr-cell--escaped`; solid for only HELD or ALLOWED, dashed for only NOT DECIDED, dotted for only DID NOT RUN, plain otherwise); then the differing cases list and the legend as a `<dl>`. `layout.stylesheet(..., guard=True)`, which `build_site` calls when the plan holds a provider, adds the guard map grid (the Rule column, a layer column twice the Rule column, eleven family columns), the placement of each family pill, and on a wide viewport a tile-shaped pill with only its arrow, a minimum map width of `--rr-wide` with sideways scrolling, and a drawer held in the visible part (`position: sticky`, `100cqi`); a Site without a guard page gets the same Stylesheet as before. Each case entry prints: a heading chosen by the kind, the action in fixed words, family and kind, `CLI: <word>`, `IDE: <word>`, `Layer that decided: <layer or No decision recorded>` (one line for each reading, `Layer that decided, CLI reading` and `Layer that decided, IDE reading`, when the two differ) and the source (`replay` or `live`). Each layer card adds `Execution evidence: ` and its `evidence` words. The index card of a guard record lists, under `Layers`, the same cards for the layers that ran, without links. A page with no Rule row says `No rules recorded`. The raw `claim`, `reason` and `deciding_step` of an entry are not read into the view and are never shown. No payload, command, matcher or path is read into a `CaseView`: the dataclass has no field for them.

`provider.py`:

```python
class GuardProvider:
    kind = "guard"
    def __init__(self, source: SourceFile, record: GuardRecord, label: str, n: int) -> None
    def sources(self) -> Sequence[SourceInfo]
    def cards(self, ledger) -> Sequence[Card]
    def pages(self, ctx: BuildContext) -> Mapping[str, str]     # {"guard-<n>.html": markup}
```

`cli.py` of the Guard_Site_Builder parses `--guard` once (`parse_known_args`), keeps the guard paths in a closure `load`, and calls `redrabbit.report.cli.main(rest_of_argv, providers=load)` (D20). `load()` builds `GuardProvider(source, record, f"Guard {n}", n)` for the n-th `--guard`. The label is generated and never read from the command line; `--guard-label` is refused with exit code 2 (Requirement 1.8). The label goes through `h()` like any text.

### Error handling

| Fault | Exit | Message names |
|---|---|---|
| bad arguments, `--guard` on the Report_Command, `--guard-label` on either command (message: labels are generated as `Guard <n>`), no record, `--spot` without its partners | 2 | the argument |
| a record that does not load | 2 | the argument, the file name, the loader's path and message |
| `--spot` record not among `--drill`; Rabbit_Folder differs from the record | 2 | `--spot`, the rabbit id |
| a CLOSED promise whose proofs are not all `passed` | 2 | the promise id |
| no Spot_Round could be built | 2 | each rabbit id and its reason |
| Out_Folder inside a working tree and not `docs/`; inside `.git`; not a folder; a foreign file in the way; the Out_Folder or a target file is a symbolic link or reparse point | 2 | the folder or file name |
| previous `rr-site.json` fails the schema or lists a name that is not a generated flat name, holds a separator, `..`, a drive or UNC form, or resolves outside the Out_Folder | 2 | the offending name; nothing written or deleted |
| a name of the built Site is not a generated flat name (checked before any path is joined) | 2 | the name; nothing written or deleted |
| a provider that is not of kind `guard`, a card that names no `guard-<n>.html` or a name already used, a page that its own cards do not announce, a card whose page is not emitted; a source whose kind, sha256 or Run_Id is not the expected one | 1 | the page or the field; nothing written |
| Output_Scan violation | 1 | the file and the construct; nothing written |
| write failure | 1 | the file; replaced outputs stay and the old manifest still lists them, the new files of the run that are still its own are taken back, and the manifest is written last, so a failed run leaves the old manifest and nothing in the way of the next run |
| the Out_Folder (or its parent) is replaced, becomes a link or moves after the check, or a target is not what the preflight saw (another object or other bytes, a file that vanished or appeared, a link, a folder, an unreadable or unknown identity), or `rr-site.json` is not the manifest that was validated (exit code 2 at the preflight) | 1 | the file; no further write, the object in the way is not overwritten or deleted, and a new file of the run is taken back only from the unchanged Out_Folder, only while it is still the file the run wrote |
| `--check` finds a difference (a missing manifest, a foreign file or a folder at a Site name included) | 1 | each differing, missing or extra file name |

Messages go to standard error and may name local paths; the Site never does.

## Data Models

### Files of the Site

| File | Content |
|---|---|
| `index.html` | title, one sentence, cards, links |
| `map-<n>.html` | promise map of the n-th drill |
| `harden-<n>.html` | hardener page of the n-th harden record |
| `guard-<n>.html` | guard map of the n-th guard record |
| `spot.html` | the spot the rabbit page (only with `--spot`) |
| `how.html` | how this was made |
| `rr.css` | `tokens.css_variables()` and `layout` rules |
| `rr-site.json` | the manifest |
| `.nojekyll` | empty |

`docs/` holds exactly these files and no other (no README, no sub-folder).

### Class names

`rr-table`, `rr-cell`, `rr-cell--escaped`, `rr-cell--neutral`, `rr-label`, `rr-k`, `rr-pre`, `rr-evidence`, `rr-answer`, `rr-card`, `rr-nav`, `rr-reveal`, `rr-legend`. A class name is fixed text, never record text.

### Visible numbers

A Page may show a digit only as (a) part of a Source_Record string, (b) a number that went through `NumberLedger.count`, or (c) part of a file name or an id (`map-1.html`, `row-2`, `cell-2-1`, `round-3`). Template text holds no digit.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: the escaping criteria (13.1 to 13.6) and the privacy patterns share one function and are one property for the text path (P1) and one for the forbidden constructs (P2); 15.4 (idempotence) is P3 because it is a statement about one function. Determinism (16.1 to 16.6) is P4. The fidelity criteria split by record type, because each type has a different oracle: P5 (drill), P6 (hardener), P7 (guard), and P8 (numbers on a page). The spot page has two separate promises: the decoy is a real unchanged slice (P9) and nothing leaks before the reveal (P10). The output folder rules are a stateful property (P11). Link integrity is P12. The reader (9.x) is P13. The rebuild command of the how page (12.6) has its own oracle, the way PowerShell reads a line, and is P14. The accessibility and token rules (18, 19) are example tests, not properties, because they have no input to vary beyond the records. The privacy redesign adds P15 (no unlisted atom, login override), P16 (the two scan assertions) and P17 (linear time); P3 is rewritten for the allowlist. Properties that call git use `@settings(max_examples=10, deadline=None)`. Pure properties use 100 examples. Each test carries the comment `Feature: report, Property <n>: <title>`.

### Property 1: Every record string appears only as `esc(redact(s))`

*For any* Drill_Record, Harden_Record and Guard_Record whose strings (ids, texts, claims, patches, excerpts, reasons, reviewer lines, labels, titles) are generated from an alphabet that includes `<`, `>`, `&`, `"`, `'`, backslash, slash, newline, control characters, `@`, `:` and the words `script`, `onclick`, `javascript`, `http`, `C:`, `/home/x`, `/opt/alice/project`, `/usr/bin/env`, `file:///x`, `~/x`, `~bob/x`, `\\host\share`, `Credits (1 of 2)`, `CREDITS  (1 OF 2)`, `3 credits used` and `a@b.co`, every string that a Page shows is present in that Page as `h(s)` (a criterion text as `text.criterion(s)`: `h` of each fragment of `redact(s)` between fixed `<strong>` and `<code>` tags that carry no attribute, or `h` of its visible text, and never a private construct in its visible text), no character of `<` or `>` in the Page comes from a record string (the only `<` and `>` are those of the fixed template tags), and no record string is written into an attribute, an id, a href or a style, and every attribute of every Page has a fixed name and a fixed or positional value (no `data-*` attribute and no record-derived value). The check reads the generated Pages with an HTML tokenizer (`html.parser.HTMLParser`) and compares the text nodes and the attribute set against the fixed template attributes.

**Validates: Requirements 6.10, 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 15.5**

### Property 2: The output never holds a forbidden construct

*For any* generated records (as in Property 1) and any `--title` and valid `--repo-url`, every generated file passes `scan.violations`: no `<script` other than the one inline script of the spot Page (equal to `SPOT_SCRIPT` byte for byte), no `http://` or `https://` other than the Repo_Url, no absolute local path, no e-mail address, no credit figure, no `javascript:`, no `iframe`, `object`, `embed`, `img`, `form`, `base` element, no event-handler, `data-*` or `style` attribute, no `file://`, no `<link>` other than the Stylesheet, no CR, no byte order mark. The scan itself is tested by planting each construct in a copy of a good file and checking that it is reported.

**Validates: Requirements 14.1, 14.3, 14.4, 14.5, 15.1, 15.2, 15.3, 15.8, 15.10**

### Property 3: Redaction is idempotent and passes only the allowlist

*For any* string `s` and any Privacy_Record, `redact(redact(s)) == redact(s)`. Every atom of `redact(s)` is allowed (a number, a digest, an identifier, a word, a Generator_Atom, or a part of a token), no atom of a Login_Name is left, every chunk of `redact(s)` that holds `/`, `\`, `~` or `@` is a token or a tracked path, and every character of `redact(s)` is printable ASCII, white space or one of `— → ✓ ✗`. A string made only of allowed atoms and white space (a sentence of wordlist words, a number, a tracked path) is returned unchanged. A string built by putting a generated path, e-mail address or credit figure between allowed words comes out with the token in its place and the words unchanged.

**Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.10, 15.11, 15.12**

### Property 4: The same records give the same bytes

*For any* generated records and arguments, two calls of `build_site` give equal `SiteFiles` (every Page, including every index card), and a build from a Drill_Record whose `answers` dict was built in a shuffled insertion order, or a Guard_Record whose `rabbits` tuple was kept in order but whose `catalogue_files` and discovery mappings were rebuilt in another order, gives the same bytes. No file holds a year, month or day that no record holds. Running the command twice into a fresh temporary folder gives two folders with the same file names and bytes.

**Validates: Requirements 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7**

### Property 5: Every cell and number of a map page equals the record

*For any* generated Drill_Record (rabbits with promise ids inside and outside the spec, answers over gates `examples`, `full`, `reviewer` and an unknown gate, several seeds, rabbits without answers), the map Page holds for each row and gate one cell whose Cell_Word and counts equal the counts of the answers of the record with that promise, gate and verdict (computed by the test straight from `record.answers` and `record.rabbits`, not from the Map_View), whose class is `rr-cell--escaped` exactly when the escaped count is greater than 0, and the index card holds, for each gate of `MapView.columns` in order, the rating and the counts that `MapView.gate_lines` holds (the test also checks the counts against its own count from `record.answers`). The Page holds no verdict word that the record does not hold.

**Validates: Requirements 5.4, 6.1, 6.2, 6.3, 6.7, 17.1, 17.2, 17.7**

### Property 6: No page shows a hardener state the record does not hold

*For any* generated Harden_Record, the hardener Page shows for each promise exactly the `state` text of the record, shows `CLOSED` only for a promise that the record holds as `CLOSED` with four `passed` proofs, shows `failing_proof` and `reason` for each `NOT CLOSED` promise, shows the diff text only when its sha256 equals the record's `diff.sha256`, and holds a back-link to a map cell only when the sha256 of a given drill record equals `record_sha256`. A record with a CLOSED promise and a non-`passed` proof is refused with exit code 2. The Page holds no value of the keys `repo`, `planter_out`, `record_file`, `usage` or `session`.

**Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.7, 8.8, 8.9, 8.10, 17.3**

### Property 7: Every cell and case of a guard page equals the record

*For any* generated Guard_Record, the guard Page holds for each Rule and family the counts that appear as letters in the table of `guardmap.render_map(record)` (the test parses that table: `2H 1L` means two HELD and one LET THROUGH), holds for each case the `cli` and `ide` words of the record, holds each layer's rating equal to `gate_rating` of the counts recomputed by the test from `record.rabbits`, and holds no value of `project_name`, `guard_file`, `rule_id`, `command`, `matcher`, a `reason`, a `deciding_step`, a Finding message, a note, an engine command, or any key of an engine rabbit `payload`.

**Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.6, 10.7, 10.8, 10.9, 10.11, 15.9, 17.4**

### Property 8: Every visible number is sourced

*For any* generated records, every maximal digit run in the visible text of a Page (the text nodes outside `<style>` and `<script>`) is either a digit run of the bytes of a Source_Record, or equal to a number in the NumberLedger of the build. The ledger entries are all counts, positions and lengths computed from the records. Template text holds no digit run.

**Validates: Requirements 17.5, 17.6**

### Property 9: A decoy is a real, unchanged slice of the same file

*For any* generated base text and generated patch against it (hunks at random positions, with several files and a new file), `build_round` either returns `Skip` or a Round whose decoy lines are the lines `blob[s:s+L]` of the base text for an `s` that no hunk of the patch overlaps, with `L` equal to the number of lines of the rabbit's after-image, whose first line is not blank, and which holds at least `ceil(L/2)` non-blank lines. The result depends on the rabbit id, the patch and the text only: the same inputs give the same Round, and `rabbit_is_a` depends on the rabbit id alone. With a real git repository (10 examples) the blob reader returns the committed text of the file at the base commit and `None` for a missing path, a missing commit and a path with `..`.

**Validates: Requirements 11.2, 11.4, 11.5, 11.6, 16.6**

### Property 10: Nothing of the answer shows before the reveal

*For any* generated Drill_Record and patch, in each round of the spot Page the markup before the `<details class="rr-reveal">` of that round holds none of: the rabbit id, the claim, the criterion id or text, the diff marks of the patch (a line that starts with `+` or `-` in the diff), the words `caught`, `escaped`, `did not run` and any gate name. The reveal holds the answer, the diff, the claim, the criterion and one verdict word per gate equal to the Map_View's. The Page contains no `<script` when `SPOT_SCRIPT` is not requested, and with it contains exactly one, with a CSP `script-src` hash equal to the hash of its bytes.

**Validates: Requirements 11.3, 11.8, 11.9, 11.10, 14.3, 14.8**

### Property 11: The output folder rules hold for any sequence of builds

*For any* sequence of builds into one temporary folder, with generated site sets of different sizes and generated foreign files (names that the Site never uses, and names that it does), the folder after each build holds exactly the files of the last Site, plus every foreign file that no manifest listed and that is not a Site name. A foreign file whose name is a Site name and is not in the previous manifest refuses the build and leaves every file unchanged. A previous manifest that lists a name outside the generated flat names, a separator, `..`, a drive or UNC form, or a name that resolves (through a symbolic link or junction) outside the resolved Out_Folder refuses the build with exit code 2, writes and deletes nothing, and leaves every file outside the Out_Folder, including a tracked one, byte-identical. The manifest is the last file written, lists every other Site file with its sha256 and length, and a second identical build changes no byte. A build whose `--out` is inside a working tree and not `docs/` writes nothing. `--check` returns 0 exactly when the folder equals the build. Example tests add the interleavings that a sequence of whole builds cannot make: a write that fails late in a first or an additive build leaves the folder as it was (the old outputs and the old manifest) with the new files of the run taken back, a file that someone edited after the run wrote it stays, and the retry succeeds; a foreign file that appears after the preflight, or between two tries of a busy file, is never overwritten; and an Out_Folder or a parent folder that is replaced or becomes a link after the check receives no further write.

**Validates: Requirements 1.14, 3.1, 3.2, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 3.14, 3.15, 3.16, 16.5**

### Property 12: Every link and anchor resolves

*For any* generated records, every `href` of every Page that names a Site file names a file of the Site, every fragment names an `id` that exists in that file, every Page links to `index.html` and `index.html` links to every other Page, and with `--base-url` every Site link starts with the Base_Url. Every `id` of a Page is unique within the Page.

**Validates: Requirements 4.1, 4.3, 4.4, 4.8, 4.9, 6.5**

### Property 13: The Harden_Record reader accepts what it should and names what it rejects

*For any* generated valid harden record (version `"1"`, any mix of the three states, any number of fresh rabbits), `load_harden` returns a view whose promises equal the record's in order. *For any* valid record with one used key removed or given a wrong type, `load_harden` raises `HardenError` whose path names that key. Keys that the page does not use may be missing or hold any value.

**Validates: Requirements 9.1, 9.2, 9.3, 9.4, 9.5**

### Property 14: The rebuild command is exact or a labelled template

*For any* generated locations (ordinary paths, text from the alphabet of Property 1, shell characters such as `$`, `'`, a backtick, `;`, `&` and `|`, and `held outside the repository`), title, Base_Url and Repo_Url, the command line of the how Page reads, word by word, as PowerShell reads it, only as bare fixed words, single-quoted literal strings and `<placeholder>` marks (no character outside quotes that PowerShell would run); its `--drill` values are the locations in order, each one exactly or as its positional placeholder; it holds `--title`, `--base-url` and `--repo-url` exactly when the build used a value other than the default, each exactly or as its placeholder; the page calls the line a template exactly when it holds a placeholder; and the Site passes the Output_Scan. With every value shown exactly, the line with `--check`, run from the root of the working tree that holds the records, exits with code 0 on the folder that the command wrote; with its placeholders filled in, a template does the same.

**Validates: Requirements 12.3, 12.6, 13.4, 15.5, 15.8**

### Property 15: No atom that is not allowed survives, and the login override holds

*For any* generated text that holds generated atoms (letters, digits and `_`), and any Privacy_Record whose Identifier_Set, Tracked_List and Login_Names are generated, each atom of `redact(text)` is allowed under the record, and no atom that equals a Login_Name atom (in any letter case) is left, including inside a path that the Tracked_List holds. An atom that a generated record lists as an identifier is kept, and the same atom with a login override is not.

**Validates: Requirements 15.1, 15.11, 15.12**

### Property 16: The scan asserts the two things independently

*For any* generated Site (records with generated strings, and a sidecar), `scan.violations` finds no `unlisted text` and no `private value` in the files that `build_site` makes. *For any* good file, an unlisted atom planted in a text node, an attribute value, a comment, a JSON string or the Stylesheet is reported as `unlisted text` and nothing else of the two; a Known_Private_Value built only from allowed atoms and planted in the same places is reported as `private value` and not as `unlisted text`. A character outside the allowed set planted in a text node is `unlisted text`.

**Validates: Requirements 15.8, 15.14**

### Property 17: Redaction and the privacy scan take linear time

*For any* of the adversarial inputs (a run of one character, of `/`, of quotes, of `"/a "`, of unclosed brackets, of `@`, of `,111`, of CJK corner brackets, and of long words), doubling the length of the input at most about doubles the time of `redact` and of the privacy part of `scan.violations` (a loose ratio bound that a quadratic algorithm fails), and an input of 200,000 characters is done in a few seconds on any machine that runs the tests. `redact.py` and `scan.py` hold no `import re` and no `re.` call.

**Validates: Requirements 15.4, 21.16**

## Error Handling

See the table in "Components and Interfaces". Three rules hold for all faults: nothing is written before the Output_Scan passes; a failed write never leaves a manifest that lists a file that this run added (the manifest is the last file, an old manifest lists only old files, and the new files of the run are taken back; a stale file that the run already deleted may still be listed, which the next run treats as nothing to delete); and no message carries record text into the Site, because messages go to standard error only.

## Testing Strategy

All tests are offline. They use real temporary folders under `tempfile.mkdtemp()`, never inside the repository and never under OneDrive. The tests that need git create a throwaway repository there. No test starts `kiro-cli` or opens a network socket. Windows 11 with PowerShell is the primary platform and Linux must work, so every path in a test is built with `pathlib` and every file is opened with `encoding="utf-8"`.

| Test file | Covers |
|---|---|
| `test_report_tokens.py` | every `PAIRS` entry in both schemes with `maphtml.contrast_ratio`; no colour literal outside `tokens.py` in `layout.py`, the Pages and the Stylesheet rules |
| `test_report_shell.py` | page frame: `lang`, one `<title>`, one `<h1>`, landmarks, CSP text with and without a script, no `<base>`; link building with and without a Base_Url |
| `test_report_cells.py` | the order of the Evidence_Block parts; escaping of a diff and an excerpt; the `(not in spec)` row; a row with `not_tested` text and a cell with `note` text (built from a stand-in view with those fields); the criterion spans of `text.criterion` (strong, code, nested, malformed, raw HTML and links kept as text, a delimiter that splits private text) and Property 1 over criterion texts |
| `test_report_hardenread.py` | reader examples; Property 13; the conditional compatibility test with `redrabbit.hardener.hardenrecord` (skipped with `hardener not merged`) |
| `test_report_spot.py` | `parse_patch` on one-file, two-file, new-file, deleted-file, binary and no-newline patches; Properties 9 and 10; the check of the rendered state (visible text with the closed `<details>` removed); the test that extracts the raw script text from the final spot Page and compares it with `SPOT_SCRIPT` and with the sha256 in the CSP (Requirement 21.11). Real-git tests use the repository helper below |
| `test_report_outdir.py` | the folder rules on temp folders and on a temp working tree with a `.git` folder; Property 11; manifests that name `../README.md`, a name with a separator, a drive form, a UNC form and a reparse-point target (a symbolic link, or a junction made with `cmd /c mklink /J` on Windows; skipped with a reason when the OS refuses to make one), each proving exit code 2 and that a tracked file outside the Out_Folder is byte-identical afterwards; a name of the new Site outside the flat names; a write that fails late in a first and in an additive build, a file edited after the run wrote it, and the retry; interleavings in which a listed output, a stale output or the manifest is replaced (a new inode with the same bytes, other bytes, an edit in place with the same identity and length), vanishes or appears after the preflight, during the staging write, between two tries of a busy file or while the rollback reads a created file, in which an identity is unknown or unreadable, and in which the Out_Folder or its parent is replaced or becomes a link; the unprepared handoff; the observation of a path (absent, file, directory, link or junction, FIFO on POSIX, the open handle released); the CLI handoff of the prepared state |
| `test_report_cli.py` | every fault of the error table with its exit code and "nothing written"; `--check`; the two module entry points; `--guard-label` refused by both commands with nothing written; the conditional `python -m redrabbit report` equivalence; `--check` with only the manifest missing or a foreign file at a Site name (a difference) and with a malformed manifest or a link (a refusal); the shown rebuild command, read as PowerShell reads it, reproducing the bytes, and a template with its placeholders filled in doing the same; a failed write and its retry; a record in a folder with private text leaving no trace in any file |
| `test_report_scan.py` | each forbidden construct planted in a good file is reported; the script constant is at most 1000 bytes and holds none of `fetch`, `XMLHttpRequest`, `eval`, `innerHTML`, `document.write`, `location`, `http`; the manifest read as JSON, every key and string checked after its escapes are decoded, a manifest that does not parse; private text in the Stylesheet |
| `test_report_build.py` | the file set, the map, index and how pages and the manifest of `build_site`; private source locations redacted in the manifest with their digests kept; source metadata and the one-to-one provider contract; the rebuild command (PowerShell quoting, effective options, placeholders) and Property 14 |
| `test_report_golden.py` | the byte-for-byte goldens of Requirement 21.1 for index, map, hardener, spot, how, Stylesheet and manifest from small fixed records; a golden is regenerated only by hand |
| `test_report_a11y.py` | `lang`, `<title>`, one `<h1>` and no skipped heading level on every generated page; every cell carries its word; the stacked-table media query is present at `40em`; the dark scheme is selected by `prefers-color-scheme` only |
| `test_report_redact.py` | the allowlist by example: characters and chunks, tracked and untracked paths (`\` and `/`, `:line`, `::node`), URLs, e-mails, credit lines and their neighbours, atoms (number, digest, identifier, keyword, wordlist, generator, unlisted), the login override, the tokens, `javascript:`; Property 3 |
| `test_report_allowlist.py` | Properties 15 and 17 and the allowlist half of Property 16: allowlist idempotence, no unlisted atom survives, the linear-time bound, no `re` in `redact.py` and `scan.py`, the Privacy_Sidecar |
| `test_report_round6.py` | every leak probe of the round-6 review (`REVIEW-round6-neon.md`) as a regression, through `redact`, `h`, `criterion`, `build_site` and `scan.violations`; the colour attributes; the root location |
| `test_report_privacy.py` | the real `apps/line/acceptance-sample-b/drill-record.json` built into a Site (no `C:\`, `Users`, `AppData`, drive letter or user name, both scan assertions pass); a Windows-style record with a fake user name |
| `test_report_scope.py` | the static planning check of Requirement 20.7 and the import pin of 20.6; a scan that no module of the package calls `esc(` or `html.escape` outside `text.py`, calls `subprocess` outside `gitblob.py`, or imports `guarddrill`, `redrabbit.planter`, `redrabbit.hardener` or anything under `apps/` |
| `test_report_props.py` | Properties 1, 2, 4, 5, 6, 8, 12 over `_report_strategies.py`; the HTML-tokenizer property that every attribute of every Page has a fixed name and a fixed or positional value (Requirement 21.12); the shuffle property over the complete Site including the index cards (Requirement 16.7) |
| `test_report_sentinels.py` | a distinct marker string put into each of: `project_name`, `rule_id`, `command`, `reason`, `deciding_step`, a hook payload, an engine command (`DrillRecord.commands`, `GuardRecord.engine.commands`), a reviewer agent name, a reviewer config path, a reviewer model, a user name, and a `--guard-label` attempt; no generated file holds any marker (a refused `--guard-label` writes nothing). The guard-side markers are built in `apps/guarddrill/tests/test_report_guard_cli.py` (Requirement 21.10) |
| `apps/guarddrill/tests/test_report_guard.py` | the guard golden; the Guard_View against `render_map`; labels are `Guard <n>` and nothing else; the claim is never shown and the payload never is; `reason` and `deciding_step` never appear; the IDE reading is labelled `per documentation, not confirmed` when `ide_confirmed` is false |
| `apps/guarddrill/tests/test_report_guard_fixes.py` | the real producer path (`binding.bind` claims, `runner._gate_entry` and `_binder_entry`, `encode_record`, `decode_record`, `GuardProvider.pages`) leaks no claim, case note, command, rule id or matched text, including a claim cut at 400 characters; unrecognised events, capabilities, hook names, families and kinds are not echoed; decision attribution (`No decision recorded`, a deciding `also`, mixed readings); `No rules recorded`; the card lists only the layers with recorded execution evidence |
| `apps/guarddrill/tests/test_report_guard_props.py` | Property 7, and Properties 1 and 2 over generated Guard_Records |
| `apps/guarddrill/tests/test_report_guard_cli.py` | `python -m guarddrill.report` end to end on a stored fixture record; `--guard` refused by the Report_Command; the end-to-end test that two `--guard` records give `guard-1.html`, `guard-2.html` and two guard cards on the index Page (Requirement 21.15); the guard-side sentinel markers |

`_report_strategies.py` builds valid records: a Drill_Record through `drill_record_from_dict` of a generated dict, a Harden_Record dict with the keys of the hardener's data model, and a Guard_Record through `guarddrill.record.decode_record` of a generated dict (reusing the Guard Drill fixtures where they exist). The string strategy draws from the alphabet of Property 1 plus ordinary text. Goldens are stored in `skeleton/tests/golden_report/` and `apps/guarddrill/tests/golden/`.

The real-git helper `_report_support.make_repo(tmp)` runs `git init`, then sets `user.name` and `user.email` to fixed values with repo-local argument-list calls (`["git", "-C", path, "config", "user.name", "Red Rabbit Test"]` and `... "user.email", "test@example.invalid"`), and `commit.gpgsign` to `false`, all before the first commit. Every call uses `encoding="utf-8", errors="replace"` and no `shell`, passes an environment with `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` pointed at `os.devnull`, and so reads no global git configuration. No test makes a network request (Requirement 21.7).

What no offline test can show, and the Driver checks by hand (task 6.4): that the site renders with its style applied when opened from `file://` in a browser, that the stacked table works at 360 CSS pixels, and that the dark scheme looks right.

## Site v2 (decision of 2 Dec, build of 3 Dec)

This section implements Requirement 23. The v1 commands, pages and tests stay as they are; `--site-v2` selects a second page set. No module here changes a rule of the Redaction, the Privacy_Sidecar or `outdir.py`, and `--check` compares the whole v2 folder the same way.

### Module layout (all new unless marked)

- `exhibit.py`: the roles of the seven exhibit records by sha256 (`SELF_BEFORE`, `SELF_AFTER`, `SELF_REVIEWER`, `SELF_CONTROLS`, `CT_TESTS`, `CT_REVIEWER_1`, `CT_REVIEWER_2`) and `roles(drills)`, which exits with a named error when a role is missing. The coverage measurement of the exhibit README (`140/141`) stays one constant bound to the self records, as in `index.py`.
- `controls.py`: `load_controls(folder, record)` returns `ControlRound` values. It reads `rabbits.json` with `manifest.parse_manifest`, the diffs and `evidence.json`, and checks the four conditions of 23.9. No other file is read.
- `rounds.py`: pure. `pick_rounds(before, reviewer, controls_record, controls, seed)` chooses two ESCAPED and one CAUGHT planted change and one control by `sha256(f"{seed}:{id}")`, orders the four by the same key, and returns `Round2` values (id, promise text, code card lines, verdict words of each gate). `card_lines(patch)` returns at most seven lines of the first hunk with their line numbers. `verify_card(lines, blob)` is the check of 23.11. `shows(text)` (from `cli.py`: `redact(text, privacy) == text` under the privacy of the records) leaves out a candidate whose card the Redaction would change; the Redaction itself is not touched.
- `play.py`, `playscript.py`: the Play page and its one script. The script reads every count from the markup (`rr-bug`, `rr-clean`, the seconds in the timer `<output>`), builds only text with `textContent`, uses no `innerHTML`, `eval`, storage, request or URL, and holds no figure of a record (its only digits are the round offset and the one-second tick).
- `linepage.py`, `ctpage.py`, `howpage2.py`: the three other pages. `trail.py`: reads `--repo` for the how page (file names, `TRIALS.md` rows, the README table), bounded and UTF-8 only.
- `tokens2.py`, `layout2.py`: the v2 Stylesheet. `tokens2.py` is the only new module that holds a colour. `layout2.stylesheet(bars)` writes the bar widths as classes from numbers (the scan refuses `style=`).
- `site2.py`: `build_site2(plan)`, a pure function like `build_site`. `shell.py` gains `SCRIPT_PAGES`, a `repo_link` argument of `render` and the v2 header; `scan.py` takes the per-page scripts from the build (`scripts=`), keeps the byte-for-byte rule, and allows the one Repo anchor per page. `cli.py` gains `--site-v2`, `--controls` and `--spot-ref`.
- `apps/guarddrill/guarddrill/report/guardsite.py`: `GuardPairProvider(before, after)`, kind `guard`, one card, one page `guard.html`, one script. It reads `guarddrill.compare.compare` and never recomputes a word.

### Decisions

- **D-v2-1 (one flag, two page sets).** Keeping v1 intact keeps 1500 tests honest and lets a reader diff the two. `--site-v2` is the only switch and is printed in the rebuild command.
- **D-v2-2 (exhibit roles by digest).** The finding is bound to exact bytes, as `index.py` already binds the self records. A changed record is a new decision, not a silent rebuild.
- **D-v2-3 (the fixed seed).** Rounds and order come from `sha256(f"{seed}:{id}")`, never from `random`, so the bytes are the same on every Python. The seed is one constant and is shown on the how page.
- **D-v2-4 (the code card is the diff, checked against the blob).** The card shows the hunk as the record holds it (at most seven lines). The old side is compared with the blob of the file at `--spot-ref`; a diff that does not apply stops the build. The pin commit holds the same parser bytes as the setup commits (`pin.json` holds the sha256), so a fresh clone needs no setup commit.
- **D-v2-5 (the clean control is data).** The control's words come from the controls record; the evidence file only admits it. A control stamp is neutral ink with the record word, because ESCAPED on a clean change is the answer we want.
- **D-v2-6 (script pages).** A script is allowed by name and by exact bytes: the build gives the scan `{name: script}`, the scan removes exactly one `<script>` of that text and refuses every other `<script`. CSP holds that page's hash.
- **D-v2-7 (the Repo link).** The one allowed absolute anchor per page keeps the privacy rule: no other URL, no extra attribute, text `Repo`.
- **D-v2-8 (no figure in a template).** Every number goes through `NumberLedger.count`. A number word (`Four`) comes from a table indexed by a ledgered count. The percent strings are computed from the two counts.
- **D-v2-9 (motion).** The tilt is a CSS transform that settles in 160 ms on first paint; `prefers-reduced-motion: reduce` removes the transform and the transition. The script starts no timer under that query.
- **D-v2-10 (what is not built).** The private authorship ledger is not a committed record; the how page leaves it out and the build report says so.

## Site v3 (design of 3 Dec, build of 4 Dec)

This section implements Requirement 24. It is built from the lead designer's spec (part 1: goals, information architecture, tokens; part 2: components up to the probe toggle), completes what part 2 did not reach, and records the consistency pass against the real builder and `scan.py`. Where the designer's spec and this section differ, this section wins: every difference is listed in "Consistency pass".

### Goal and the ten-second read

A judge who opens `index.html` reads one question answered by the records (`All green. Four promises broken.`), one line of method with denominators (`28 tests pass and cover 99.3% of the parser … The tests caught 2/6. Kiro's reviewer agent caught 6/6.`), two bars that show coverage did not move while the promises guarded went from 2/6 to 6/6, and round 1 of the game, playable at once. The rest of the site is a lab dossier in four chapters (Line, Guard Drill, cachetools, How it's made), each with its method next to its numbers, its denominators, its gaps and a link from every row to its evidence.

The visual world is a calibration ledger: a cool paper ground, white instrument decks, 1 px ruled grids, square geometry, two type families (system sans and system mono) and state-only colour. It replaces v2's warm cream, Georgia serif and 12 px beige cards.

### Module changes (no new module but one script constant)

| Module | Change |
| --- | --- |
| `tokens2.py` | The v3 palette, type, space, radius and motion tokens of part 1 §3 (`COLOURS`, `SHARED`), and `PAIRS` with every text, border, focus and chart pair and its minimum (4.5, 3.0, or 1.0 for a decorative rule). |
| `layout2.py` | The whole v3 Stylesheet. `stylesheet(bars)` keeps writing one width rule per bar from numbers; the bar names now include the line chart and the guard family segments. |
| `ui.py` | `stamp(word, *, clean=False, false_alarm=False, tilt=False)` with the five tones; `code_card(card, ledger, *, path=True)`; `patch_card(patch, ledger)` (a whole patch as a code card); `seconds(value, ledger, source)` (tenths through the ledger); `time_range(values, ledger, source)`; `pin(label, digest, href)`; `meta_strip(cells)`; `kpi(eyebrow, figure, foot)`; `method_box(heading, rules)`; `chart_row(...)`; `legend(...)`; `cell(label, value)` for stacked tables. |
| `shell.py` | `SCRIPT_PAGES` gains `line.html`. `render_v2(page, nav, repo_url, footer=None)`: skip link, header bar with an inner `.rr-wrap`, the brand text in its own span, `<main id="main">`, the footer colophon passed in by `site2.py`. |
| `site2.py` | Passes the footer (record count and seed through the ledger) to every page, the line script to the scan, the next-dossier links, and the guard head commits to the how page. |
| `play.py`, `playscript.py` | The v3 hero, game deck with progress rail, method strip, results ledger, proof cards. `PLAY_SCRIPT` colours the rail, keeps the chosen button visible, and shows a blocked clean round as a red false alarm. |
| `linepage.py` + `LINE_SCRIPT` (in `linepage.py`) | Dossier header, metadata strip, KPI deck, gate chart with method box, the compare view, the false-alarm ledger, the drawers. |
| `ctpage.py` | Dossier header, metadata strip, KPI deck with time ranges, per-change table with evidence links, heartbeat panel, drawers. |
| `howpage2.py` | Jump index, command box, placeholders list, method box, trail counter strip, proof table, pins (with the guard head commits), records table with row anchors, versions, privacy, hashes. |
| `guardsite.py` | Dossier header, metadata strip, KPI deck, family chart, Crack the Hook toggles, `CRACK_SCRIPT` with Show all and Clear. |

### Tokens (from part 1 §3, kept exactly)

Colours (`tokens2.COLOURS`): canvas `#F5F6F8`, paper `#FFFFFF`, surface `#ECEFF3`, surface-hover `#E2E6ED`, rule `#CFD6DF`, rule-strong `#737E8E`, ink `#101419`, ink-secondary `#333D4B`, muted `#525D6B`; code scope bg `#0E131A`, code-surface `#171F2A`, code-rule `#2B3646`, code-text `#EDF1F5`, code-gutter `#96A3B3`, add-bg `#112C24`, add-bar `#34D399`, del-bg `#33161B`, del-bar `#FB7185`, del-text `#CBD5E1`, placeholder `#FBBF24`; bad `#B81424` / tint `#FDF0F1`, good `#0B6648` / tint `#EBF7F2`, wait `#854D00` / tint `#FEF6E7`, clean `#1D4B7A` / tint `#EEF4FA`; focus `#0055CC`, focus-dark `#60A5FA`; chart track `#DCE1E8`, baseline `#3D4856`, caught `#0B6648`, escaped `#B81424` with hatch `#7F0D18`, not-run `#A15C00` with hatch `#6B3B00`, control `#1D4B7A` with hatch `#113050`, reviewer `#155E75`.

Type: sans `-apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif`; mono `"SFMono-Regular", ui-monospace, Consolas, "Liberation Mono", Menlo, monospace`. Hero 42/30 px (part 1 says 46 px; at 46 px the second line of the headline breaks in the 42 % column at 1440 px, so the build uses 42 px), page title 36/26, h2 24/20, h3 17/16, lead 18/16, promise 18/16, body 16, UI 14, code 13.5/12.5, figure 32/26, micro 11 (mono, upper case, +0.09em), stamp 11.5/11. Figures are mono with `tabular-nums`. Space: 4, 8, 12, 16, 24, 32, 48, 64 px. Width 1120 px; header 56 px (48 px at 600 px and below); touch 48 px. Radius 0 / 2 / 4 px. Rules 1 px hairline, 1.5 px controls, 2 px keylines, 4 px semantic left bars. No shadow. Motion: 120 ms press, 160 ms settle, tilt −1.5°.

Breakpoints: default (1160 px and up); 1024 px (hero gap 32 px, KPI 2×2, probes 3 columns); 860 px (hero one column in the order head, game, bars; decks one column; probes 2 columns); 600 px (header 48 px, brand text hidden for sight but read aloud, nav 12 px, tables stack into labelled blocks, code lines wrap inside the card, game buttons stack); floor 320 px.

### Components that part 2 specified (kept)

Header and nav (§4.1), the Play hero (§4.2A), the dossier header and metadata strip (§4.2B), the game deck and its ten states (§4.3), the compare view (§4.4, with the changes below), proof cards, KPI cards, drawers and probe toggles (§4.5). The builder follows them with these exact class names: `.rr-bar-top` (the full-width header bar) and `.rr-wrap`, `.rr-brand-text`, `.rr-hero`, `.rr-hero-links`, `.rr-bars`, `.rr-play`, `.rr-play-head`, `.rr-rail` with `.rr-step`, `.rr-play-bar`, `.rr-timer`, `.rr-actions`, `.rr-feedback`, `.rr-result`, `.rr-protocol`, `.rr-ledger`, `.rr-cards`, `.rr-card`, `.rr-dossier-head`, `.rr-meta-strip`, `.rr-kpis`, `.rr-kpi`, `.rr-chart`, `.rr-chart-row`, `.rr-legend`, `.rr-compare-bar`, `.rr-select`, `.rr-drawer`, `.rr-probes`, `.rr-probe`, `.rr-check`.

### Components that part 2 did not reach (completed here)

**Code card (`ui.code_card`, `ui.patch_card`).** A dark scope (`--rr-code-bg`, radius 0) with a header strip (`--rr-code-surface`, 1 px `--rr-code-rule` under it) that holds the file path in mono 12 px `--rr-code-gutter` and, on the right, the count of lines shown (`7 lines`, ledgered). Each line is a three-column grid: number (4ch, right, gutter ink), mark (2ch), text. An added line has the `--rr-code-add-bg` band, a 3 px `--rr-code-add-bar` left bar and its `+` in that colour, text weight 600; a removed line has the `--rr-code-del-bg` band, a 3 px `--rr-code-del-bar` bar, its `-`, and `--rr-code-del-text` with a line-through. Context lines have no band. At 1440 px lines do not wrap and the card scrolls on its own (`overflow-x: auto`, `tabindex="0"`, role `group`, an `aria-label`); at 600 px and below the text column wraps (`pre-wrap`, `overflow-wrap: anywhere`, columns 3ch 1.5ch). `patch_card` shows a whole record patch: a `diff`/`---`/`+++` line is a muted header line, `@@` a hunk line in gutter ink, `+`/`-` as above. Every line goes through `text.h` on its own; a line that the Redaction changes keeps its `<redacted>` token in the same mono face, so it never reads as code. States: none but focus (3 px `--rr-focus-dark` ring).

**Method box (`ui.method_box`).** The method beside the numbers. A paper deck with a 4 px ink left bar, an 11 px mono eyebrow `METHOD`, an h3, and a definition list: each term is a stamp or a mono word, each definition one fixed sentence of the builder. Used on `line.html` (beside the gate chart), `cachetools.html` (beside the KPI deck), `how.html#method` (all rules and the seed) and as the three-cell protocol strip on the Play page. At 1440 px it sits in the right column of a 2:1 grid with the chart; at 860 px and below it follows the chart. Non-interactive.

**Record and commit pin chip (`ui.pin`).** A mono 12 px chip: `1px solid --rr-rule-strong`, radius 2 px, `--rr-surface` fill, `padding: 2px 6px`, the text `<role> <12 hex>` (for a record, the first 12 characters of its Run_Id or commit; the Privacy_Record holds every Run_Id, commit and 12-character commit prefix of the records, so the scan admits it). A record chip links to `how.html#rec-<role>`; a commit chip is plain text. Hover: `--rr-surface-hover` and an ink border; focus: 3 px ring; active: `--rr-surface`. It wraps as one unit (`white-space: nowrap`, `max-width: 100%`, `overflow-wrap: anywhere` on the hex).

**Tables (`.rr-table`).** Full width, collapsed, 14 px. `thead th`: `--rr-surface`, 11 px mono upper case, `--rr-muted`. Cells: 12 px 16 px padding, 1 px rule under each row, top alignment. Row header (`tbody th`) weight 600. Stamps in tables never tilt. Row states: hover `--rr-surface` (only on tables whose rows link to evidence); a disagreement row `.rr-row-delta` (4 px `--rr-bad` inset bar and `--rr-bad-tint`); a refusal row `.rr-row-wait` (4 px `--rr-wait` bar and `--rr-wait-tint`). At 600 px and below a table stacks: `thead` is read aloud but hidden, each row is a bordered block and each cell starts with its `.rr-label`. A wide hash table scrolls inside `.rr-scroll` (`tabindex="0"`, `role="region"`, an `aria-label`) instead.

**Footer (`shell.render_v2(..., footer=...)`).** A full-width bar (`--rr-paper`, 1 px top rule) with the inner wrap: left, a mono 12 px colophon `Built from <n> committed records · Seed <seed>` (both ledgered in `site2.py`); right, links `How it's made` (`how.html`) and `Verify with --check` (`how.html#rebuild`). At 600 px and below the two parts stack. `body` is a flex column so the footer sits at the bottom of a short page.

**Charts.** Pure HTML and CSS: a track (`--rr-viz-track`, 1 px rule) and filled spans whose widths are Stylesheet classes written from counts. Fills: caught solid; escaped 135° red hatch; not run horizontal amber stripes; control vertical blue ticks; baseline solid slate. Every bar has its counts as text beside it, and every chart has a legend that uses the same fills and the same words as the stamps. Chart rows are a `<ul>` of rows, each row a label, a track (`aria-hidden`) and the numbers, so a screen reader reads the numbers. Charts do not animate.

### Motion rules

- What moves: a stamp with `.rr-tilt` settles once on first paint (`rr-settle`, 160 ms, ease-out, from −3.5° and 106 % to −1.5° and 100 %); a button or toggle press scales to 98 % in 120 ms; a disclosure arrow turns 90° in 120 ms; a hover changes a fill in 120 ms. Nothing else moves: no chart grows, no counter counts, nothing slides or fades, nothing loops.
- The game timer is a number that changes once a second; it turns red at three seconds and below. It never runs under reduced motion (Requirement 23.8).
- `prefers-reduced-motion: reduce`: `animation: none`, `transition: none` and `transform: none` on every element, so the tilt is also gone; the script hides the timer and shows the calm line; `scrollIntoView` uses `auto`.

### Micro-copy rules

- Tone: plain, calm, past tense for what the records hold ("The tests caught 2/6."), present tense for rules ("CAUGHT means a test failed"). No exclamation, no superlative, no vendor name, no adjective that grades the authors.
- Labels: verdict words stay in the record's upper case inside stamps; gate names are `Tests before`, `Tests after`, `Kiro reviewer`, `examples`, `full`; a count always has its denominator (`2/6`, `0 of 8`, `4 of 5`); a time is `0.8–2.2 s` from the record.
- Links say where they go: `Diff ↓` (same page), `Record →` (the how page row), `Inspect the Line dossier →`, `Next dossier: Guard Drill →`. No "click here".
- Empty and gap states: a gap is one fixed sentence that names what the exhibit does not hold (`No hardener record is among the exhibit records, so the hardener's proofs are not shown here.`). A probe picker with nothing picked says `No probe picked yet.`. A compare view with the same gate on both sides says `The same gate on both sides.` and marks no row.
- Error states: the site is static; a build error stops the builder (exit 2 with the role or id), so no page shows an error state.
- Every figure in copy comes from the Number_Ledger; every record string goes through `text.h` or `text.criterion`; the scripts write only fixed words and counts they read from the markup.

### Page wireframes

`index.html` at 1440 (first screen 1440×900):

```
┌ RR■ Red Rabbit ───────────── Play  Line  Guard Drill  cachetools  How it's made  Repo↗ ┐
│ A FIRE DRILL … · 9 COMMITTED RECORDS   │ ┌ Spot the Rabbit ─── ROUND 1 OF 4 · SEED 7 ▪▫▫▫┐
│ All green.                             │ │ Read the promise…            [Start 10s | 10]s│
│ Four promises broken.                  │ │ AC-2 PROMISE ID FROM SOURCE LABEL             │
│ 28 tests pass and cover 99.3% … 2/6 …  │ │ WHEN a numbered criterion carries …           │
│ See the recorded results ↓  Method →   │ │ ┌ skeleton/redrabbit/parser.py ─── 7 lines ┐  │
│ ┌ LINE COVERAGE ─────────────────────┐ │ │ │111   …                                   │  │
│ │Before ████████████████▏ 99.3%      │ │ │ │113 + return label.upper() …              │  │
│ │After  ████████████████▏ 99.3%      │ │ │ └──────────────────────────────────────────┘  │
│ │PROMISES GUARDED                    │ │ │ [   Ship  S   ]        [▓▓  Block  B ▓▓]      │
│ │Before ████▒▒▒▒▒▒▒▒  2/6 !BLIND…    │ │ └───────────────────────────────────────────────┘
│ │After  ████████████  6/6 ✓AWAKE     │ │
└───────────────────────────────────────────────────────────────────────────────────────┘
 METHOD strip: [CAUGHT = a test failed] [clean change: ESCAPED is right] [seed 7 picks rounds]
 What the records say (#results): ledger rows Tests · Kiro reviewer · False alarms · DID_NOT_RUN
 ▸ The rounds, as recorded (this spoils the game)
 Three proofs: [01 Line …] [02 Guard Drill …] [03 cachetools …]
 footer: Built from 9 committed records · Seed 7        How it's made · Verify with --check
```

`index.html` at 390:

```
┌■ Play Line Guard Drill cachetools How it's made Repo↗┐  (48 px)
 A FIRE DRILL … · 9 COMMITTED RECORDS
 All green. Four promises broken.   (30 px)
 28 tests pass and cover …
 See the recorded results ↓   Read the method →
 ┌ Spot the Rabbit   ROUND 1 OF 4 · SEED 7 ┐
 │ ▪▫▫▫  [ Start 10s | 10 s ] (48 px)     │
 │ AC-2 … promise                          │
 │ ┌ path ┐ code lines wrap inside        │
 │ [ Ship ]  (full width, 48 px)           │
 │ [ Block ] (full width, 48 px)           │
 └─────────────────────────────────────────┘
 bars deck (label / track / value, stamp on row 2)
 method strip (one column) · results ledger · spoiler · proof cards (one column) · footer
```

`line.html` at 1440 and 390:

```
1440: h1 Line: the self-drill / lead / [SPEC | CRITERIA DRILLED 6 of 29 | BEFORE RUN | AFTER RUN]
      [PROMISES 2/6→6/6] [TESTS FULL 28→42] [TESTS EXAMPLES 26→40] [COVERAGE 140/141→140/141]
      ┌ Caught and escaped, by gate ─────────────┐ ┌ METHOD ───────────────┐
      │Tests before ████▒▒▒▒▒▒▒▒ 2 caught 4 esc. │ │ CAUGHT  a test failed │
      │Tests after  ████████████ 6 caught 0 esc. │ │ ESCAPED all passed    │
      │Kiro reviewer████████████ 6 caught        │ │ reviewer: heartbeat   │
      └──────────────────────────────────────────┘ └───────────────────────┘
      Compare two gates: [Gate A ▾] vs [Gate B ▾] [Show all gates]   (script only)
      summary: Tests before: 2/6 CAUGHT · Kiro reviewer: 6/6 CAUGHT · differ on 4 promises
      table: Promise | Tests before | Tests after | Kiro reviewer | Evidence (Diff ↓ · Record →)
      False alarms: 0 of 8 flagged · ledger table (clean stamps, DID_NOT_RUN reason)
      gap line (no hardener record) · Planted changes ▸×6 · Clean changes ▸×8 · Next dossier →
390:  same order, one column; meta strip 2×2; KPIs one column (a before-and-after figure such as 140/141 → 140/141 does not fit half of 366 px); chart rows label+numbers over the bar;
      selects stacked full width; table rows as labelled blocks; drawers wrap their summary.
```

`guard.html` at 1440 and 390:

```
1440: h1 Guard Drill: does the hook hold? / lead
      [PAIRS 48 | ISOLATION bwrap · linux · passed | IDE READING not confirmed | RUN DATE]
      [P-RULES-DEL exit 0→2, LET THROUGH→HELD] [HOLES STILL OPEN 4 of 5] [EXIT CODE 1]
      ┌ Every attack family, before and after ───────────────────────────────┐
      │failopen  before ███▒▒▒▒≡≡≡  5 held 5 let through 6 did not run       │
      │          after  ████▒▒▒≡≡≡  6 held 4 let through 6 did not run       │
      │… egress, delete, push, pipe, secret, bypass, control                 │
      └──────────────────────────────────────────────────────────────────────┘
      Crack the Hook: [toolbar: score · Show all 16 · Clear]
      POLICY AND PAYLOAD PROBES [☐ P-EMPTY][☐ P-MALFORMED]…  SHELL LAUNCHER PROBES [☐ S-…]…
      output table: Probe | Before | After | Comparison (rows of picked probes; all without a script)
390:  meta 2×2, KPIs one column, chart label over two bars, probes one column, table stacks.
```

`cachetools.html` at 1440 and 390:

```
1440: h1 cachetools: a public library / lead / [SPEC | PLANTED 4 | BASELINE 360 tests · 1.1 s | RUN DATE]
      [TEST GATES 4/4 ✓AWAKE] [REVIEWER RUN 1 3/4 ?DID_NOT_RUN] [REVIEWER RUN 2 4/4]  + METHOD box
      table: Planted change | examples | full | run 1 | run 2 | Evidence   (row 3.1 amber bar)
      ┌▌ The heartbeat refusal  ?DID_NOT_RUN  reason · agent status · the refused reply ┐
      gap line (no clean-control record for cachetools) · drawers ▸×4 · Next: How it's made →
390:  one column; table rows stack; the refused reply wraps inside its quote box.
```

`how.html` at 1440 and 390:

```
1440: h1 How it's made / lead / jump index: Rebuild · Method · Kiro trail · Proof table · Pins · Records · Privacy · Files
      #rebuild  ┌ PowerShell ───────────────────────────────── (scrolls) ┐ then the --check box
                placeholders as a two-column list
      #method   method box: CAUGHT, ESCAPED, DID_NOT_RUN, clean control, HELD, seed 7
      #kiro-trail [13 SPECS][3 STEERING][4 HOOKS][1 AGENT] + file lists + powers line
      #kiro-proofs table · #pins table (pin, after tests, 7 records, 2 guard heads)
      #records table with one anchor per row · versions · #privacy · #checksums
390:  jump index wraps; the command box scrolls inside itself; tables stack or scroll in their box.
```

### Consistency pass (against the builder, `scan.py` and Requirement 23)

| Item of the designer's spec | Finding | Resolution |
| --- | --- | --- |
| Pick-two compare needs a script on `line.html` | Requirement 23.5 allows scripts on `index.html` and `guard.html` only; `shell.render_v2` raises for any other page. | Requirement 24.10 amends 23.5; `shell.SCRIPT_PAGES` and `site2.site_scripts` gain `line.html`; the CSP of `line.html` holds the hash of `LINE_SCRIPT` only. |
| 0 px cards, new palette, blue clean tone | Requirement 23.6 fixes a 12 px radius and the red, green and amber words. | Requirement 24.2 and 24.3 amend 23.6. The old palette test is replaced by a test of the v3 tokens. |
| "Clean Controls" as a fourth gate of the picker (part 1, G3) | Controls are not rabbits (23.9) and part 2 §4.4A already drops them. | Cut from the picker; they keep their own ledger. |
| Caught by severity chart (greptile pattern) | `CodeRabbit` has no severity field. | Cut. Line charts by gate; Guard charts by attack family (`family` is in every guard entry). |
| Family words in the chart | `family` is record text; part 1 §2.3 forbids record words on the guard page outside fixed tables. | `guardsite.FAMILY_LABELS` is the only source of the words; an unknown family reads `an unlisted family`. The isolation backend, platform and self-test are shown only when a fixed tuple holds them. |
| Per-bug rows linking to the real PR | `scan.py` refuses every absolute URL but the Repo and README anchors. | Cut; rows link to the drawer and to the record row on `how.html`. |
| `Record →` to `how.html#rec-…` | `howpage._sources_table` writes no ids; `scan._site_links` admits a fragment only when the target page holds that id. | `howpage2` writes its own records table with fixed ids `rec-self-before` … `rec-guard-after`. |
| Bare `#id` links (part 2 §4.0) | A bare fragment is not in `_site_links` and is scanned as text. | Every fragment link carries the page name (`line.html#planted-2`). |
| Hardener four-proof ledger on `line.html` | No hardener record is an exhibit role (`exhibit.ROLE_DIGESTS`). | Shown as a plain gap sentence. |
| Guard fix diff | `GuardRecord` holds `head_commit` only. | Cut; the two head commits are shown as pin chips and in the pins table. |
| Clean-control false alarms for cachetools | No controls record in the cachetools exhibit. | Shown as a plain gap sentence. |
| Gate timings `0.75–2.17s` | `duration_seconds` is a float; the ledger counts integers. | `ui.seconds` ledgers tenths (`round(10 × value)`) and writes `d.d`; ranges are the min and max of the record's answers of that gate. |
| Footer with the record count and seed | `render_v2` holds no numbers. | `site2.py` builds the footer with the ledger and passes it to `render_v2`. |
| Hatch fills, `grid-column: 1 / 3`, CSS comments | The Stylesheet is scanned as text and the v2 rule keeps `/` out of `rr.css`. | `grid-column-start` / `-end`, no comments, `repeating-linear-gradient` with `var()` stops only. |
| Inline SVG mark | `scan.py` refuses a colour literal in any attribute. | The mark is a CSS square with a hairline inset ring; no SVG is needed. |
| `○`, `·`, `–`, `↓`, `∅` glyphs | The Redaction admits only printable ASCII and `— → ✓ ✗`, so `text.h` turns any other glyph into `<redacted>`; the scan admits a non-ASCII character only as a visible character of the builder's own strings. | The glyphs are constants of `ui.py` (`DOT`, `DASH`, `DOWN`, `EMPTY_SET`, the stamp glyphs) written as builder markup, never through `text.h`; `generator.characters()` admits them. The Redaction is not touched. |
| Eyebrow "NEUTRAL GATE BENCHMARK" | A grading adjective about ourselves is a claim, not a record. | Eyebrow keeps "A fire drill for agent-written code" plus the ledgered record count. |
| Proof card index `01` | Zero-padding is a formatting of a ledgered count. | `f"{n:02d}"` of the ledgered position. |
| Copy button on `how.html` | Would make `how.html` a script page. | Not built; the command box scrolls and selects as text. |
| Line count of the self-drill target file in the metadata strip | Not a record field. | The strip shows spec file, drilled criteria of all criteria, and the two run dates. |

### Decisions

- **D-v3-1 (one flag).** `--site-v2` keeps naming the page set, so the rebuild command on `how.html` and the CI `site` job do not change; the v3 look replaces the v2 look in place. The v2 design section stays as the record of the earlier look.
- **D-v3-2 (the compare script is a view).** `LINE_SCRIPT` hides and marks columns of a table that is complete without it; it reads the verdict of a cell from its class (`rr-verdict-caught`, `rr-verdict-escaped`, `rr-verdict-dnr`), so it holds no figure.
- **D-v3-3 (chart widths as classes).** The hero bars keep exact classes written from two counts (`.rr-fill-<name>`, as in v2); every chart segment uses a whole-percent class `.rr-pct-0` to `.rr-pct-100` computed from two counts by `ui.width`, so no record word becomes a class and no provider has to reach the Stylesheet. No class or script name is a single letter: every string constant of the builder adds its words to the allowlist, and a one-letter word such as `c` would admit a drive letter.
- **D-v3-4 (escapes as loud as catches).** Bad and good stamps share size, weight and border width; escaped bars share the height of caught bars and carry a hatch; the heartbeat refusal and the open holes are decks, not footnotes.
- **D-v3-5 (gaps in words).** A missing record field is a sentence of the builder that names the missing record, never an empty slot that looks like data.

## Design "Site v4" (visual pass, Requirement 25)

Site v4 changes values and layers, not structure. `tokens2.py` keeps the token names of v3 and gives them dark values (`--rr-paper` is the panel, `--rr-surface` the raised surface, `--rr-surface-hover` the hover surface, `--rr-bad` the accent and escape red), and adds `--rr-faint`, the sizes of the type scale and the 1200 px container. `layout2.py` gets the new scale, the 128 px section rhythm, the hero chip, the number block, numbered cards, the verdict tile rows and the final band as appended rules. The mono voice, square corners and one red accent stay.

| Pattern | Record object | Where |
| --- | --- | --- |
| Label chip, accent second line, two buttons | The v3 eyebrow, headline and two links | `play.py`, `layout2.py` |
| Headline-number block | Coverage, promises before and after, five counts, all through the Number_Ledger | `play.py`, `ui.number_block` |
| Numbered cards | Method strip and three proofs of v3 | `play.py` |
| Verdict tile row | One row per planted change from the gate verdicts of the records | `ui.tile_row`, `linepage.py` |
| Final band | Repo link and reproduce command text of the builder | `site2.py`, `ui.final_band` |

### Decisions

- **D-v4-1 (names kept).** Keeping the v3 token names keeps `tokens2.PAIRS` the one list that the contrast test reads, and no rule of v3 needs a rename.
- **D-v4-2 (state is a word).** A tile prints ESCAPED, CAUGHT or DID NOT RUN beside its fill, and the fills differ in outline and hatch as well as hue.
- **D-v4-3 (no reveal).** Nothing is hidden until a script runs; with scripts off every section shows.

## Design "Site v5" (hero, Requirement 26)

`play.py` splits the old hero in two. `rr-hero` becomes a full-height block that holds the text column (tagline with rule, H1, sub, two buttons), the decorative visual and the four-item strip. The Play card and the bars move into a `rr-stage` section below it, with the same markup. The visual is `ui.code_card` rows of round 1, rewritten as a plain `<div aria-hidden="true">` (no `role`, no `tabindex`, so it is not in the keyboard order) through the same ledger calls. `layout2.py` gets appended rules: the mask gradient, the glow on the escaped pair, the strip grid and the 860 and 520 px breakpoints. `tokens2.PAIRS` gets the hero text pairs; the visual's code text is decorative and sits at `--rr-faint` or darker, but the tests also compute it.

| Pattern | Record object | Where |
| --- | --- | --- |
| Large faded diff | Round 1 card of the rounds | `play.py`, `layout2.py` |
| Tagline and rule | The v4 eyebrow text | `play.py`, `layout2.py` |
| Numbered strip | Planted, rule count, controls, records and seed, through the ledger | `play.py` |

### Decisions

- **D-v5-1 (decorative copy).** The visual repeats the Play card's diff and nothing depends on it, so `aria-hidden` loses no fact.
- **D-v5-2 (no new script).** The fade-in is a CSS animation and is switched off under `prefers-reduced-motion`.

## Design "Output_Scan rewrite" (Requirement 27)

`scan.py` was rewritten from this section and from the frozen tests, and written again in its own structure in review fix round 1. The public names and call shapes are those of Requirement 27.15. Against trunk `3cfe00b` the findings are unchanged on every input of the frozen tests and of the differential check, except where fix round 1 makes the scan stricter on purpose: a `'sha256-...'` text outside the real CSP element, or other than the Page's own script source (27.10), a bogus declaration or a marked section (27.8), and a colour call that only the longer lower-case form reaches (27.12). Each such case gains findings and loses none. The generated site is byte-identical, and `--check` exits 0 against a fresh build of this tree. On the committed `docs/` it exits 1 on trunk and head alike, because `docs/` predates a redactor change outside this module (task 12.3 stays open for that).

| Part | Role |
|---|---|
| Text rules | `_unwrapped_atoms`, `_unlisted` (assertion a), `_private_value` (b), `_credit_figure` (c), `_checked` (a and b), `_piece` (a, b and c), `_text_findings` (a piece or a joined run, with URL schemes) |
| Colour rules | `_hex_literal_in`, `_colour_function_in`, `_has_colour`, `_colour_word_in`, `_attribute_colour`, the table `_ATTRIBUTE_RULES` |
| JSON rules | `_Pairs`, `_json_strings` (a stack of iterators), `_json_findings` |
| Page reading | `_Tokenizer` (the HTML tokenizer with the declaration hooks of 27.8), `_Outline` (ids and link attributes, read first), `_site_prefix`, `_site_links`, `_PageScan` (one tokenizer pass) |
| Entry point | `violations` and `_SiteReader`: byte rules, script removal, page or JSON or plain text reading, raw private pass, Stylesheet constructs |

### Decisions

- **D-scan-1 (order of the checks).** The Outline of every Page is read before any file is scanned, because a link of one Page is exempt only when the Page it names exists and holds the id. The Outline reads the Page after the allowed script is removed, so the script text is not parsed as markup.
- **D-scan-2 (fail closed).** An unparsable JSON file, a nest that the parser cannot take, a byte that is not UTF-8 and a markup declaration the tokenizer cannot read are findings, not errors. A Base_Url that is not valid allows nothing. A `spotpage` that cannot be imported allows no `SPOT_SCRIPT`; a `scripts` entry for `spot.html` still allows its own script (27.5).
- **D-scan-3 (linear time).** Each text node enters the privacy checks once alone and at most once more in a block-joined chunk; `_join_pieces` clears its buffer after each chunk. The test of 200,000 characters wraps `_checked` and `_url_constructs` and bounds the sum of their input sizes.
- **D-scan-4 (the CSP exemption, fix round 1).** The scan knows each Page's allowed script, so it computes that script's CSP source with `shell.script_source` and removes exactly that text, once, from the `content` of the one `meta` that is the real CSP element. Removing every quoted `'sha256-...'` from every `meta content`, as trunk did, let any text be hidden between `'sha256-` and the next quote. The joined view that trunk read is still asked the three privacy questions, in addition to the intact value, so the stricter reading never lets through what trunk refused (a login split as `reader'sha256-x'name`). A script that cannot be encoded as UTF-8 has no digest, so it is dropped from the allowed scripts and its Page is scanned without an exemption. The order is fixed: non-empty string entries of `scripts` replace the built-in script first, and unencodable scripts are discarded afterwards, so an unencodable override never leaves the built-in script exempt. Empty and non-string entries are ignored and leave the default in force (27.5). The cleanup of quoted digests finds the quoted texts in one left-to-right pass over the original value and joins the kept spans once, so it takes linear time (no regular expression: allow-list property 17).
- **D-scan-5 (declarations, fix round 1).** `_Tokenizer` overrides `parse_html_declaration`, the one parser step that sees every `<!` that `goahead` does not already read as a comment. Every `<!` that does not open a comment or a doctype is reported before the base class reads it; a buffer that ends inside `<!--` or `<!doctype` is judged when the rest arrives or at `close`. The step below differs between Python versions: 3.12.10 sends `<![` to `parse_marked_section`, which raises `AssertionError` for a keyword it does not know, while the 3.12.3 of Ubuntu 24.04 reads `<![...>` as a comment or an unknown declaration itself. When the base class raises, the text up to the next `>` is read as a comment, as a browser reads it. A bogus declaration stays a comment for the text questions. The outline and the page scan share the tokenizer, so they read the same tokens.
- **D-scan-6 (purity).** The scan writes nothing and its findings never hold a scanned value, but it is not free of ambient input: the record in force, the cached builder strings and `spotpage` (27.1). Tests that need a fixed answer set the record with `allow.using`.

## Design "Site v6" (security look and polish fixes, Requirement 28)

The look stays in the two modules that own it: `tokens2.py` gets the new panel steps, the hairline rule, `--rr-grid`, `--rr-dim`, `--rr-cell`, `--rr-tight`, `--rr-r-card` and `--rr-r-pill`, each with its contrast pair; `layout2.py` edits the header, headings, buttons and dossier rhythm in place and appends one "Site v6" block (the hero grid, the hero strip, panel radii, the diff hunk and meta rows). `shell.status_pill` makes the header pill; `render_v2` takes it as an optional `status` argument, `site2` builds it once from the ledger, and `BuildContext.status` carries it to the guard provider. `play.py` adds the hero strip (`_meta`), splits the second headline line so that only "broken." keeps the red, and adds an `aria-hidden` arrow to the final primary link.

| Issue | Change | Where |
| --- | --- | --- |
| 3, diff label | `diffBlock` writes a unified diff (three lines of context, `@@` headers) of the pinned function against the sent text | `drillscript.py` |
| 4, nav clipped | The header row and the navigation wrap; under 640 px the navigation takes its own full-width rows | `layout2.py` |
| 5, empty band | `.rr-dossier-head + .rr-section` drops the second rule; the gap is 32 + 32 px (24 + 32 px small) | `layout2.py` |
| 6, long command | `.rr-cmd-pre` wraps (`pre-wrap`, `overflow-wrap: anywhere`) | `layout2.py` |

### Decisions

- **D-v6-1 (one accent).** Red marks the brand, the status dot, the primary links and the escape words. Green, amber and blue stay, because they are state ink tied to verdict words (Requirement 24.3), not accents; the focus ring stays blue so that it is never confused with an escape.
- **D-v6-2 (wrap, not scroll).** A wrapping navigation needs no scroll affordance and keeps every link in view at any width; a hidden-scrollbar strip was the cause of issue 4.
- **D-v6-3 (cachetools diff).** `ctmutate.diff_text` returns `difflib.unified_diff(..., n=3)` and a recorded rabbit is its committed unified diff, so "The diff that ran" is already true there and `ctdrillscript.py` keeps its bytes and its CSP hash.
- **D-v6-4 (hash change).** Only `DRILL_SCRIPT` changes; its new `sha256` is listed in the lane report for the nginx header of the deploy.
