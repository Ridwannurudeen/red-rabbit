# Implementation Plan: slice

## Overview

This plan adds `python -m redrabbit drill` and `python -m redrabbit render` to the `redrabbit` package in `skeleton/`. Work flows from the shared building blocks (records, agents, inputs, output files), through the pure parsers and checks, the map view and both renderers, the user reviewer gate, and the two commands, to the sample B acceptance folder and the acceptance run.

All code is Python 3.12 with the standard library, `pytest` and `hypothesis==6.150.0`. Every `open()` and every file write passes `encoding="utf-8"`. Subprocesses use argument lists with `encoding="utf-8", errors="replace"`. Tests that call git use real temporary repositories in the system temp directory. No test starts `kiro-cli`. The `skeleton/` package never imports from `apps/`.

Hypothesis settings follow the design: Properties 12 and 13 call git and the stand-in process, so they use `@settings(max_examples=10, deadline=None)`. All other property tests (including Property 16) are pure or touch only a temporary folder and use `@settings(max_examples=100, deadline=None)`. Any other Hypothesis test that calls git or pytest also uses `max_examples=10, deadline=None`. Each property test carries the comment `# Feature: slice, Property <n>: <title>`.

Group 7 (added later) gives `drill` the same `--confirm-credits` rule as `plant`: one shared predicate, the refusal path in `drillcmd.run_drill`, the MCP child and tool aligned with it, every caller updated, and the tests (Requirement 17). Tasks 1 to 6 were written before that rule; where the Driver command of task 6.2 changes, it says so.

The six open points at the end of the design are implemented where they appear below:

1. Agent name capped at 100 characters: task 2.2.
2. `tools` or `allowedTools` that is not a list of strings is a read-only problem: task 2.2.
3. Ids over 20 characters cut with `...` in the text map: task 3.2.
4. The Gate_Line `did not run` count comes from `gate_ratings`, while cell counts add the synthetic "no answer recorded" entries: task 3.1.
5. A User_Reviewer reply needs an `AGENT:` line as well as its verdict line: task 4.2.
6. A last `VERDICT:` line that is malformed gives no verdict, even beside a valid marker line (fail-closed): task 2.3.

## Tasks

- [x] 1. Shared foundations: records, agents, permission rules, output files, inputs
  - [x] 1.1 Extend `skeleton/redrabbit/records.py`
    - Add `DrillRecord.criteria: list[Promise]` with a default empty list
    - Add `kind`, `config_path` and `config_sha256` to `ReviewerSettings` with defaults `"built-in"`, `None`, `None`
    - Make `RABBIT_ID_RE` a public alias of `_RABBIT_ID_RE`
    - Extend `drill_record_to_dict` and `drill_record_from_dict`: `criteria` optional on load, each entry needs string `id`, string `text` and integer `source_line`, a repeated id raises `ValueError`
    - `kind="user"` needs a string `config_path` and a 64-character lower-case hex `config_sha256`; `kind="built-in"` needs both `null`; any other `kind` raises `ValueError`
    - An old record without `criteria` loads with `criteria == []`; `trust_tools` stays `["read_file"]`
    - Legacy migration keeps three cases apart: a `reviewer_settings` object that lacks `kind`, `config_path` and `config_sha256` loads as the built-in identity; a missing `reviewer_settings` key loads as `None`; `reviewer_settings: null` loads as `None`; `None` serialises as `null` and reloads as `None`, so a drill without the `reviewer` gate never gains an identity by a round trip
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5_

  - [x] 1.2 Extend `skeleton/redrabbit/permissionrule.py` and `skeleton/redrabbit/agents.py`
    - Rename `_validate_rules` to `validate_rules` in `permissionrule.py` and keep `_validate_rules` as an alias
    - In `agents.py` add `ExistingConfig(relpath, sha256)` and `user_spec(name)` returning an `AgentSpec` with `tools=("read",)`, `trusted=("read_file",)`, `write_root=None`
    - Add `existing_config=None` to `guarded_run`: when given, skip `write_config`, hash the config file in the worktree right before launch, and return `DID_NOT_RUN` with a reason naming both hashes when it differs
    - Leave every existing call of `guarded_run` and the Built_In_Reviewer behaviour unchanged
    - _Requirements: 7.6, 7.7, 7.8, 7.11_

  - [x] 1.3 Create `skeleton/redrabbit/outfiles.py`
    - `write_text_file(path, text)`: reject text that contains `\r` with `ValueError`, write UTF-8 without BOM and with LF to a temporary file in the same folder, then `os.replace` it over the target
    - `write_record(path, record)`: write `json.dumps(drill_record_to_dict(record), indent=2)` plus a final LF through `write_text_file`
    - No temporary file may remain in the folder
    - _Requirements: 6.6, 6.7, 12.8, 13.11_

  - [x] 1.4 Create `skeleton/redrabbit/inputs.py`
    - Define `InputError(ValueError)` (exit code 2) and the frozen dataclass `SpecInfo(spec_rel, sha256, criteria)`
    - `resolve_repo(repo)`: `git rev-parse --show-toplevel` and `replay._resolve_commit(repo, "HEAD")`; the error names the Repo
    - `read_requirements(repo, base_commit, spec)`: resolve a relative `--spec` against the Repo, reject a real path that leaves the Repo, read `requirements.md` with `git show <sha>:<path>` as bytes, decode UTF-8, call `parse_requirements`, reject no criteria and repeated ids (the message includes parser warnings)
    - `check_gate_names` accepts only `examples`, `full`, `reviewer` once each; `check_seeds` rejects an empty list and repeated integers; each message names the offending value
    - Create no worktree and write no file
    - _Requirements: 1.7, 1.8, 2.1, 2.2, 2.3, 2.4, 2.8, 6.2_

  - [x] 1.5 Write property test for the drill record round trip
    - Create `skeleton/tests/_slice_strategies.py` with `st_drill_record()` (unique criterion ids, rabbits some of which name no criterion, answers for any subset of rabbits per gate and seed, hostile strings, optional built-in or user reviewer settings, model or `None`)
    - Create `skeleton/tests/test_slice_records.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 9: The drill record round-trips**
    - Also check that removing `criteria` loads as `criteria == []`, that a repeated criterion id raises `ValueError`, and that `kind="user"` without a path and a 64-character hash raises `ValueError`
    - Legacy and null cases (round-trip and legacy tests): a `reviewer_settings` object with only `kind`, `config_path` and `config_sha256` removed loads as the built-in identity; a record with `reviewer_settings = None` serialises to `"reviewer_settings": null`, and that dictionary, and the same dictionary with the key removed, both load as `reviewer_settings is None` (never a built-in identity); a `user` identity is unchanged by a round trip
    - **Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**

  - [x] 1.6 Write unit tests for the agents and permission rule changes
    - Create `skeleton/tests/test_slice_agents.py`
    - `guarded_run` with `existing_config` writes no config file, leaves the file bytes unchanged and answers `DID_NOT_RUN` naming both hashes when the file differs
    - `user_spec` gives the trust flags `("read_file",)`; `validate_rules` and the `_validate_rules` alias behave the same
    - Use a stand-in script, never `kiro-cli`
    - _Requirements: 7.6, 7.8, 8.8, 15.1_

- [x] 2. Pure parsers and checks: manifest, read-only check, reply parser
  - [x] 2.1 Create `skeleton/redrabbit/manifest.py`
    - Frozen dataclass `ManifestEntry(diff, criterion, description)`
    - `parse_manifest(text, diff_names, criterion_ids)` is pure and raises `InputError` for: invalid JSON, not an object with a `rabbits` list of objects, a missing, extra or non-string key (message names the entry position), a `*.diff` file with no entry, a `diff` that is not a plain file name of an existing `*.diff` or is repeated, an unknown `criterion` (message names the diff, the unknown id and the ids that exist), an empty description or one with CR or LF, a file name whose Rabbit_Id does not match `RABBIT_ID_RE`
    - Several entries with the same criterion are accepted and manifest order is kept
    - `load_rabbits(folder, repo, criteria)` reads `rabbits.json` and each diff as UTF-8 with `newline=""`, computes `patch_id` with `replay._patch_id` (exit 2 naming the file when git gives no id), and returns `(CodeRabbit, diff_text)` pairs with `situation=""` and `status="planted"`, `promise_id` the criterion id and `claim` the description
    - Also reject a missing Rabbit_Folder, no `*.diff` file and no manifest, naming the folder
    - _Requirements: 2.5, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10_

  - [x] 2.2 Create `skeleton/redrabbit/readonly.py`
    - Frozen dataclass `ReadOnlyReport(problems, name, model, config)` and the pure function `check_read_only(config_bytes)`
    - Decode UTF-8 JSON and require an object with a `name` matching `[A-Za-z0-9._-]` (open point 1: cap the name at 100 characters so the live entry id stays within 128 characters)
    - Inspect `tools` and `allowedTools`: report `*`, names starting with `@`, and `write`, `fs_write`, `str_replace`, `delete`, `shell`, `bash`, `execute_bash`, `execute_pwsh`, naming the tool (open point 2: a `tools` or `allowedTools` value that is present but not a list of strings, and a missing `tools` list, are problems)
    - Report a non-empty `mcpServers` object and `includeMcpJson: true`
    - Call `permissionrule.validate_rules`; when the earlier steps leave the rules malformed, skip the universal-rule step and the probes
    - Require the two explicit universal deny rules: a rule with capability `fs_write`, effect `deny` and a `match` list that contains `**`, and a rule with capability `shell`, effect `deny` and a `match` list that contains `*`; report each missing rule by name ("missing universal fs_write deny rule", "missing universal shell deny rule")
    - Run the probes as a consistency check on top of the universal rules, with real captured payloads through `permissionrule.evaluate_rules(config, tool, tool_input, ("read_file",), "", "")`: `fs_write` and `str_replace` (field `path`) on `README.md`, `src/pkg/mod.py`, `.kiro/agents/x.json` and `docs/a/b/c/deep.txt`; `execute_pwsh` (field `command`, capability `shell`) on `git status` and `rm -rf /`; use no made-up `shell` tool name
    - Report each probe whose result is not `decision == "denied"` at `deciding_step == "deny_rule"`, naming the tool, the capability and the subject; passing the probes never makes a config acceptable without the two universal rules
    - Pure function: reads no file, environment variable or git state; problems accumulate in one report; the config of sample B (`tools` `["read"]`, `fs_write` deny on `**`, `shell` deny on `*`) gives no problem
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.11, 8.12, 8.13_

  - [x] 2.3 Create `skeleton/redrabbit/replyparse.py`
    - Frozen dataclass `ReplyVerdict(verdict, reason, form, line)` and the pure function `parse_reply(reply, rabbit_id)`
    - Compare stripped lines, case-sensitive on `VERDICT`, `PASS`, `BLOCK`
    - Marker form through `reviewer.parse_markers(reply, [rabbit_id])`
    - Verdict form: the last line starting with `VERDICT:` must fully match `VERDICT: PASS` (ESCAPED, reason that the agent passed the diff) or `VERDICT: BLOCK (\S+):([0-9]+) (\S.*)` (CAUGHT, reason `<path>:<line> <reason>`)
    - Open point 6 (fail-closed): a last `VERDICT:` line that is malformed gives no verdict, even when a valid marker line exists; two valid forms that differ give no verdict; two that agree report the marker form; exactly one valid form is reported; otherwise no verdict with a reason that says the verdict is missing or garbled
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.10, 10.11_

  - [x] 2.4 Write property test for manifest validation
    - Create `skeleton/tests/test_slice_manifest.py` with `st_manifest()` (a manifest and a folder listing, then zero or one fault) and `@settings(max_examples=100, deadline=None)`
    - **Property 10: Manifest validation accepts exactly the valid manifests**
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.10**

  - [x] 2.5 Write property test for the read-only check
    - Create `skeleton/tests/test_slice_readonly.py` with `st_agent_config()` that mutates the known-good template (tools `["read"]`, deny rules for `fs_write` on `**` and `shell` on `*`) and `@settings(max_examples=100, deadline=None)`
    - **Property 11: The read-only check refuses every agent that could write**
    - Cover each mutation of the design, including a removed or narrowed universal deny rule, an allow rule in front so a probe is not denied at `deny_rule`, a name over 100 characters and a `tools` value that is not a list of strings; also check the sample B shape gives no problem and that two calls on the same bytes give equal reports
    - **Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.11, 8.12**

  - [x] 2.6 Write property test for the reply parser refusing invalid replies
    - Create `skeleton/tests/test_slice_replyparse.py` with `st_reply()` (valid marker lines, valid and invalid `VERDICT:` lines, prose, whitespace) and `@settings(max_examples=100, deadline=None)`
    - **Property 4: The reply parser never answers without a valid verdict line**
    - Include the fail-closed case of open point 6
    - **Validates: Requirements 10.4, 10.5, 10.7, 10.11**

  - [x] 2.7 Write property test for the reply parser verdicts
    - Add to `skeleton/tests/test_slice_replyparse.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 5: The reply parser gives the verdict its lines state**
    - **Validates: Requirements 10.1, 10.2, 10.3, 10.6, 10.10**

  - [x] 2.8 Write property test and regression test for denied probes without universal rules
    - Add to `skeleton/tests/test_slice_readonly.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 16: Denying the probes is not enough**
    - Generate configs that deny `fs_write` on exactly the probe paths (`README.md`, `src/pkg/mod.py`, `.kiro/agents/x.json`, `docs/a/b/c/deep.txt`) and `shell` on the probe commands, with a universal `shell` deny and an allow rule or no rule for `fs_write` on at least one other path; assert a problem names the missing universal `fs_write` deny rule although every probe is denied at `deny_rule`; repeat with `fs_write` and `shell` swapped (probes denied, no `shell` deny on `*`)
    - Regression example test: a config that denies the five current probes (`fs_write` on `README.md`, `src/pkg/mod.py`, `.kiro/agents/x.json`, `shell` on `git status` and `rm -rf /`) but allows writing another path (for example `fs_write` on `notes/other.txt`) must fail the check
    - **Validates: Requirements 8.5, 8.6, 8.13**

- [x] 3. Map view, text map and HTML map
  - [x] 3.1 Create `skeleton/redrabbit/mapview.py`
    - Frozen dataclasses `AnswerView`, `RabbitView`, `CellView`, `RowView`, `GateLineView`, `MapView` as in the design
    - `build_map_view(record)` is pure: rows from `record.criteria` in spec order, plus one `(not in spec)` row only when a rabbit's `promise_id` names no criterion
    - Columns are the gates in `record.answers`, ordered `examples`, `full`, `reviewer`, then the rest ascending
    - Fill cells from `promisemap.promise_map(record)` and `record.rabbits`, counting every seed; a rabbit with no answer in a column becomes one synthetic `DID_NOT_RUN` answer with seed `None` and the reason `no answer recorded`
    - Open point 4: Gate_Lines come from `promisemap.gate_ratings(record)` (`NOT RATED` when the rating is `None`), so the `did not run` count of a Gate_Line excludes the synthetic entries that cells add
    - `cell_label(caught, escaped, did_not_run)` gives `no rabbit`, `caught`, `escaped`, `did not run` or the count form with zero counts omitted
    - A `reviewer` answer without `detail["reply_form"]` reports form `marker` for CAUGHT or ESCAPED and takes the line from `detail["agent_line"]`
    - Read no file, environment variable, clock or git state
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 12.3, 12.4_

  - [x] 3.2 Create `skeleton/redrabbit/maptext.py`
    - `render_text(record)` and `wrap_cell(text, width)`, both pure, `WIDTH = 100`, LF only, output ends with one `\n`
    - Header: Repo-relative spec folder, first 12 characters of the Base_Commit, `started_at`, the Reviewer_Identity (kind, agent name, config path, sha256, model, trust flags)
    - Sanitise every string first: each character where `str.isprintable()` is false becomes a space, then whitespace runs collapse
    - Open point 3: the id column is as wide as the longest id, capped at 20; a longer id is cut with `...`
    - Gate columns 12 wide, criterion column takes the rest and never less than 20; with more than 6 gate columns switch to the stacked layout; no line over 100 characters in either layout
    - `wrap_cell` wraps on spaces and cuts a word longer than the width to `width - 3` characters plus `...`
    - Gate_Line form `<gate>: <rating> - caught <n>, escaped <n> | did not run <n>`; continuation lines of a row have a blank id cell
    - _Requirements: 9.6, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 14.1_

  - [x] 3.3 Create `skeleton/redrabbit/maphtml.py`
    - `esc(value)` normalises CR and CRLF to LF, replaces control characters other than LF with U+FFFD, then returns `html.escape(value, quote=True)`; every record string passes through it and nothing else reaches the output
    - `render_html(record)` is pure and LF only, with `<meta charset="utf-8">`, `color-scheme` `light dark`, a Content-Security-Policy meta with `default-src 'none'` and `style-src 'unsafe-inline'`, inline CSS only
    - No `script`, `link`, `img`, `iframe`, no `on*` attribute and no URL starting with `http`, `https`, `//` or `data:`
    - Rows are `<tr id="row-N">` with `<th scope="row">`; cells are `id="cell-R-C"`; every `id` is built from position numbers and no record string goes into an attribute
    - A cell with answers is a `details` whose `summary` is the Cell_Label, showing per rabbit the id, description, the diff in `pre`, and per answer the seed, verdict, reason and the stdout and stderr excerpts; `reviewer` answers also show reply form and reply line
    - `PALETTE_LIGHT` (`#1a1a1a` on `#ffffff`), `PALETTE_DARK` (`#ececec` on `#161616`) inside `@media (prefers-color-scheme: dark)`, and `contrast_ratio(fg, bg)`
    - Header and Gate_Lines show the same values as the text map, from the same Map_View
    - _Requirements: 9.6, 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 13.8, 13.9, 13.10, 13.11, 13.12, 14.1_

  - [x] 3.4 Write property test for criteria appearing once
    - Create `skeleton/tests/test_slice_mapview.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 2: Every criterion appears exactly once in both maps**
    - Count ids from the table id column of the text map and from `th scope="row"` in the HTML, with ids of at most 20 characters
    - **Validates: Requirements 11.2, 11.5, 12.7, 13.12**

  - [x] 3.5 Write property test for cell counts and ratings
    - Add to `skeleton/tests/test_slice_mapview.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 7: Cell counts agree with the gate ratings**
    - **Validates: Requirements 11.4, 11.6, 11.7, 11.8, 12.3, 12.4, 12.5**

  - [x] 3.6 Write property test for column order
    - Add to `skeleton/tests/test_slice_mapview.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 8: Columns follow a fixed order**
    - **Validates: Requirements 11.3**

  - [x] 3.7 Write property test for pure rendering
    - Create `skeleton/tests/test_slice_render.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 1: Rendering is a pure function of the record**
    - Check equal bytes on two renders, after a `drill_record_to_dict` and `drill_record_from_dict` round trip, and after changing the working directory, an environment variable and the clock (patched)
    - **Validates: Requirements 11.1, 11.9, 14.1, 14.2, 14.3, 14.4, 14.8**

  - [x] 3.8 Write property test for HTML escaping
    - Add to `skeleton/tests/test_slice_render.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 3: No record string reaches the HTML unescaped**
    - Strings are a unique token plus characters from `< > & " '`; parse the output with `html.parser`
    - **Validates: Requirements 13.1, 13.9, 13.10**

  - [x] 3.9 Write property test for the text map width
    - Add to `skeleton/tests/test_slice_render.py` with `@settings(max_examples=100, deadline=None)`
    - **Property 6: The text map fits 100 columns and holds no control character**
    - Hostile strings with tabs, escape sequences, long words, non-ASCII text, and up to eight gate columns
    - **Validates: Requirements 12.6, 12.8**

  - [x] 3.10 Write property test for output files
    - Add to `skeleton/tests/test_slice_render.py` with `@settings(max_examples=100, deadline=None)` (temporary folder only, no git)
    - **Property 14: Output files hold exactly the new bytes**
    - Check `write_text_file`, `write_record` and that `render_text` and `render_html` hold no carriage return
    - **Validates: Requirements 6.6, 6.7, 12.8, 13.11**

  - [x] 3.11 Write golden tests and contrast test
    - Create `skeleton/tests/test_slice_golden.py` and golden files in `skeleton/tests/fixtures/slice/` for the text map and the HTML map of a small fixed record, with LF line endings
    - The HTML record uses a criterion text and a diff that both contain `<script>` and `&`; assert that no `script` element appears
    - Assert both palettes reach 4.5 to 1 with `contrast_ratio`
    - Add `skeleton/tests/fixtures/slice/* -text` to `.gitattributes` if existing rules do not cover it
    - _Requirements: 13.3, 15.4, 15.5_

- [x] 4. The user reviewer gate
  - [x] 4.1 Add `VERDICT_STANDIN` to `skeleton/tests/_standins.py`
    - A Python script modelled on `REVIEWER_STANDIN`; `RR_STANDIN_MODE` selects `pass`, `block`, `garbled`, `both-agree`, `both-conflict`, `no-agent-line`, `no-hook`
    - It logs one JSON line per launch to `RR_STANDIN_OUT` with argv, cwd, `git status --porcelain`, the live entries and the prompt
    - Tests pass it as `--kiro-cli <python> <script>`
    - _Requirements: 15.1, 15.2_

  - [x] 4.2 Create `skeleton/redrabbit/userreviewer.py`
    - Frozen dataclass `UserReviewerConfig(relpath, config_bytes, sha256, name, model, config)`
    - `load_user_reviewer(repo, base_commit, agent_arg)`: resolve against the Repo; reject a path outside the Repo, not directly inside `.kiro/agents/`, or not tracked at the Base_Commit (`git ls-tree`); read bytes with `git show`; reject bytes that differ from the working tree and ask the user to commit first; run `check_read_only` and raise `InputError` listing every problem and stating the agent is not read-only; never open the file for writing or change its mode
    - `build_user_prompt(criterion_text, rabbit_id, patch)` is pure and holds the criterion text, rabbit id, patch and the instruction to reply in the agent's own form or, if none is defined, the Marker_Form
    - `UserReviewerGate` with `name="reviewer"`, `scope="promise"`, `starts_process=True`, and `accepts`, `settings`, `run`, `run_group`; `settings` returns `kind="user"`, `config_path`, `config_sha256`, agent name, config, `trust_tools=["read_file"]`, launch arguments from `agents.launch_args(user_spec(name), ...)`, timeout and model
    - `run_group` hashes the worktree config first (mismatch gives `DID_NOT_RUN` for every rabbit naming both hashes), then runs one agent per rabbit through `agents.guarded_run(..., existing_config=ExistingConfig(relpath, sha256))` with arguments `chat --v3 --no-interactive --agent <name> --trust-tools=read_file <prompt>`
    - Open point 5: a reply without an `AGENT:` line is `DID_NOT_RUN` through `guarded_run`, even with a valid `VERDICT:` line
    - A run that did not run, or a reply with no verdict, gives `DID_NOT_RUN` with the reason (the latter "reviewer verdict missing or garbled"); a verdict answer records `detail["reply_form"]` and `detail["reply_line"]`
    - _Requirements: 7.2, 7.3, 7.4, 7.6, 7.7, 7.8, 7.9, 7.10, 8.9, 8.10, 9.2, 9.3, 9.4, 10.8, 10.9_

  - [x] 4.3 Write property test for the user reviewer gate
    - Create `skeleton/tests/test_slice_userreviewer.py` with `@settings(max_examples=10, deadline=None)` because it calls git and starts the stand-in
    - **Property 13: The user reviewer answers only on a valid verdict, one run per rabbit**
    - Cover all seven stand-in modes, groups of one to four rabbits, config bytes unchanged, and the worktree hash mismatch case
    - **Validates: Requirements 7.6, 7.7, 7.8, 7.9, 10.8, 10.9, 15.1, 15.2**

  - [x] 4.4 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, including the existing `test_reviewer_gate.py` (Built_In_Reviewer unchanged), ask the user if questions arise.
    - _Requirements: 7.11_

- [x] 5. The drill and render commands
  - [x] 5.1 Create `skeleton/redrabbit/drillcmd.py`
    - Frozen dataclass `DrillPlan` (includes `kiro_cli: tuple[str, ...]`); `add_subparsers(sub)` registers `drill` (required `--repo`, `--spec`, `--rabbits`, `--out`; optional `--gates` default `examples full reviewer`, `--seeds` default `0`, `--reviewer-agent`) and `render` (`--record`, `--out`)
    - `--kiro-cli` is a non-empty argument-list option: `nargs="+"` and `default=["kiro-cli"]`, it takes every following argument up to the next option, so `--kiro-cli <python-executable> <script-path>` gives the two-element prefix; `check_kiro_cli(argv)` is pure and raises `InputError` naming `--kiro-cli` for an empty list or any element that is the empty string (exit 2; argparse already exits 2 for the option with no argument); the tuple is stored in `DrillPlan.kiro_cli` and passed unchanged, argument for argument, to `GateContext.kiro_cli`, never joined into a string or run through a shell
    - `prepare(args)` runs the checks in order: gate names and seeds, `check_kiro_cli`, `resolve_repo`, `read_requirements`, `load_rabbits`, the check that `--reviewer-agent` needs the `reviewer` gate (message names both options), `load_user_reviewer`; it creates no worktree, starts no gate and writes no file
    - `select_gates` maps `examples` and `full` to `gate.PYTEST_GATES[name]` and `reviewer` to `ReviewerGate()` or `UserReviewerGate(cfg)`
    - `skipped_ids(rabbit_ids, ledger, gate_names)` is pure: every rabbit id when neither `examples` nor `full` is selected, else the ids in `ledger.skipped_ids` that are in neither `planted_ids` nor `plant_errors`, in rabbit order
    - `assemble_record` fills `base_commit`, `spec_file`, `spec_hash`, `criteria`, `reviewer_settings` (only when `reviewer` was selected), `reviewer_answers_present` and the other fields the way `replay.replay` does
    - `cleanup_captured(ledger, repo) -> list[CleanupError]` (frozen `CleanupError(path, message)`): walk every worktree path of the ledger that still exists, in order, call `WorktreeManager.remove` on each, catch `WorktreeRemoveError` per path so one failure never stops the attempt on the next path, return the captured errors, never raise `WorktreeRemoveError`, and never touch the live list, so the retained live-list entry of an unconfirmed removal stays as evidence; `replay._cleanup` is left unchanged for the `replay` command
    - `execute`: `containment.verify` (exit 1 naming the install command), `snapshot_remotes`, `run_all_gates` with a `GateContext` (`promise_texts`, `kiro_cli`, `reviewer_model`) inside `try/finally` calling `cleanup_captured`, create the Out_Folder, write `drill-record.json`, read it back, `run_headcount`; when `cleanup_captured` returned errors, still write the record and run `run_headcount`, print each error as `error: could not remove <path>: <message>` on standard error, write neither map and return 1; otherwise build and render both maps from the record read back, write both, print the text map with unencodable characters replaced, and print the final line naming the Out_Folder, rabbits and answers; if a `ContainmentError` or other exception is already in flight it stays the primary error and the captured cleanup errors are printed after it
    - Exit codes: 0 on a completed drill with a passing headcount and no red clean gate baseline whatever the rabbit verdicts, 1 for `ContainmentError`, `HeadcountError` (record kept, no maps, path printed) and captured cleanup errors, 2 for `InputError`, 3 when at least one clean gate baseline is red (record and both maps written, gate not rated); codes 1 and 2 take precedence over 3; errors go to standard error prefixed `error: `; the exit is a plain return with every file handle closed, so the Windows process ends without a second traceback
    - Install no containment, change no git configuration, write nothing into the Repo
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.9, 1.10, 2.6, 2.7, 2.8, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 7.1, 7.5, 9.5, 12.9_

  - [x] 5.2 Create `skeleton/redrabbit/rendercmd.py`
    - `load_record(path)` raises `InputError` naming the file when the file is missing, not JSON, or fails the codec
    - `run_render(args)` loads the record, renders both maps, then creates the folder and writes `promise-map.txt` and `promise-map.html` through `outfiles`; on any failure it writes nothing and exits 2
    - Start no git process, gate or agent
    - _Requirements: 14.5, 14.6, 14.7, 14.8_

  - [x] 5.3 Wire the subcommands into `skeleton/redrabbit/replay.py`
    - `main` imports `drillcmd` inside the function and calls `drillcmd.add_subparsers` so `python -m redrabbit --help` lists `replay`, `drill` and `render`
    - Dispatch `drill` to `run_drill` and `render` to `run_render`; leave the `replay` command unchanged
    - _Requirements: 1.6_

  - [x] 5.4 Write property test for the skipped list
    - Create `skeleton/tests/test_slice_drill.py` with `@settings(max_examples=100, deadline=None)` (pure function)
    - **Property 15: The skipped list follows the gates and the ledger**
    - **Validates: Requirements 5.4**

  - [x] 5.5 Write property test for failed input checks, plus the refusal examples
    - Create `skeleton/tests/test_slice_inputs.py` using real temporary git repositories in the system temp directory and `@settings(max_examples=10, deadline=None)` because it calls git
    - **Property 12: A failed input check starts nothing and writes nothing**
    - Cover every fault class listed in the property; assert `git worktree list` shows one worktree, the live list is empty, the Out_Folder does not exist and the agent file bytes are unchanged
    - Add the example test that a write-capable agent config makes `drill` exit 2, starts no gate and leaves the file bytes and mode unchanged
    - Include `--kiro-cli` faults (no argument, empty-string argument) among the fault classes: exit 2, message names `--kiro-cli`
    - **Validates: Requirements 1.7, 1.8, 1.10, 2.1, 2.2, 2.3, 2.4, 2.5, 2.8, 7.3, 7.4, 7.5, 8.9, 8.10, 15.6**

  - [x] 5.6 Write end-to-end drill tests
    - Add to `skeleton/tests/test_slice_drill.py` using real temporary repos with containment installed and the `VERDICT_STANDIN`; any Hypothesis test here that calls git uses `max_examples=10, deadline=None`
    - Parser registration and argument defaults (`--help` lists `replay`, `drill`, `render`)
    - Full drill: exit 0, the three files, record fields, headcount passes, and `render` writes the same bytes as `drill`
    - Patch that does not apply: record written, no maps, exit 1
    - Missing containment: exit 1 naming the install command
    - Reviewer-only drill: `skipped_rabbit_ids` lists every rabbit and the headcount passes
    - Console printing to an ASCII stream replaces unencodable characters without an exception
    - Drill leaves no worktree and no live entry behind
    - `--kiro-cli` parsing: `--kiro-cli a b` gives `("a", "b")`, the default is `["kiro-cli"]`, no argument and `""` as an argument both exit 2 naming `--kiro-cli`, and the parsed tuple reaches `GateContext.kiro_cli` unchanged
    - Windows integration test, runs on Windows and Linux: end-to-end drill in a real temporary repo with `--kiro-cli <sys.executable> <stand-in script path>` (path containing a space); the stand-in log shows argv starting with the two prefix elements, no shell is involved, and the drill exits 0
    - Forced removal failure integration test: a test wrapper makes `WorktreeManager.remove` raise `WorktreeRemoveError` on every call for one worktree path (on Windows a stand-in child also keeps a file open inside it); assert exit 1, every other worktree was still attempted and removed, `drill-record.json` is written and loads, the live-list entry of the unremoved worktree is still present afterwards, `run_headcount` was called (a mismatch case checks that the `HeadcountError` message is printed as well), neither `promise-map.txt` nor `promise-map.html` exists, the error line names the path, and the process returns without a traceback or open handle so the temp folder can be deleted after the child is stopped
    - _Requirements: 1.6, 1.9, 1.10, 2.7, 4.3, 4.4, 4.5, 4.6, 4.8, 4.9, 5.1, 5.3, 5.4, 5.5, 5.6, 5.8, 12.9, 14.8, 15.1, 15.3_

  - [x] 5.7 Write render command tests
    - Create `skeleton/tests/test_slice_rendercmd.py`
    - Missing file, invalid JSON and codec failure each exit 2 and write nothing; `subprocess.run` is patched to fail the test if called
    - A good record exits 0 and writes both maps
    - _Requirements: 14.5, 14.6, 14.7_

  - [x] 5.8 Document the commands in `skeleton/README.md`
    - Describe `drill` and `render`, their arguments, exit codes, the rabbit manifest format and the read-only rule for a user reviewer agent
    - State that the test suite never starts `kiro-cli`
    - Document that `--kiro-cli` takes one or more arguments and that a failed worktree removal gives exit 1 with the record kept and no maps
    - _Requirements: 1.1, 1.2, 1.9, 3.2, 4.9, 5.1, 8.9, 15.1_

  - [x] 5.9 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 6. Acceptance sample B folder and acceptance run
  - [x] 6.1 Write the `rabbits.json` manifest and README in `apps/line/acceptance-sample-b/`
    - Copy `C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-spike/tools/b-rabbit-1.diff` to `b-rabbit-5.diff` byte for byte into `apps/line/acceptance-sample-b/`, keeping LF line endings
    - Read each `b-rabbit-*.diff` and the `retry-backoff` spec in `red-rabbit-sample-b` (`C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b/.kiro/specs/retry-backoff/requirements.md`) before writing the manifest
    - Write `rabbits.json` as UTF-8 without BOM: one entry per diff with exactly the string keys `diff`, `criterion` (the id of the Criterion that the diff breaks, chosen from that reading) and a one-line non-empty `description`
    - Write `apps/line/acceptance-sample-b/README.md` stating what the folder holds, how each criterion was chosen, that the same folder serves as `--rabbits` and `--out`, and that the acceptance run is started by the driver, starts real `kiro-cli` and costs credits
    - Do not run the command; check the manifest only by reading it against Requirement 3 (every diff has one entry, ids exist in the spec)
    - _Requirements: 3.2, 3.3, 3.5, 16.2, 16.3_

  - [ ] 6.2 Acceptance run (driver action, not part of the test suite)
    - The driver runs this in a terminal, with the Red Rabbit `.venv` Python and containment installed. The Kiro session does not run it, no test runs it, it starts the real `kiro-cli` and it costs credits:
      `python -m redrabbit drill --repo C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b --spec .kiro/specs/retry-backoff --rabbits C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit/apps/line/acceptance-sample-b --reviewer-agent .kiro/agents/rr-reviewer.json --out C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit/apps/line/acceptance-sample-b --confirm-credits`
    - The command needs `--confirm-credits` because the default gates include `reviewer`; without it the drill prints the Credit_Plan and exits 2 (Requirement 17). Run this task only after group 7.
    - Expected: exit code 0, and the Out_Folder holds `drill-record.json`, `promise-map.txt` and `promise-map.html`
    - _Requirements: 16.1, 16.4, 16.5, 16.6, 16.7, 17.11_

- [x] 7. Credit confirmation for the drill command
  - [x] 7.1 Add the shared Credit_Predicate to `skeleton/redrabbit/inputs.py`
    - Add `CREDIT_GATES = ("reviewer",)` and the pure `gates_spend_credits(gate_names) -> bool` (true when any name is in `CREDIT_GATES`). It reads the names only: no argument value, no environment variable, no file. It checks no name; `check_gate_names` still does that.
    - Write no second place that names `reviewer` as the credit gate.
    - _Requirements: 17.1, 17.2_

  - [x] 7.2 Add the flag and the refusal path to `skeleton/redrabbit/drillcmd.py`
    - Register `--confirm-credits` (`store_true`, no value) in `add_subparsers`; add `confirm_credits: bool = False` to `DrillPlan` and fill it in `prepare` with `bool(getattr(args, "confirm_credits", False))`.
    - Add `CREDITS_LINE` (exactly `drill starts kiro-cli and costs credits. Nothing was started. Run it again with --confirm-credits to confirm.`) and the pure `plan_text(plan)` (repo, base commit first 12 characters, spec folder, rabbit count, gates, credit gates, `--kiro-cli` prefix).
    - In `run_drill`, after `prepare` and before `execute`: when `gates_spend_credits(plan.gates)` and not `plan.confirm_credits`, print `plan_text(plan)` and `CREDITS_LINE` to standard output and return 2. Input faults still return 2 with their own message and no plan. Call no `input()`, read no environment variable, and create no worktree, process, file or folder on this path; `containment.verify` is not called.
    - Leave `execute`, `select_gates` and the record unchanged.
    - _Requirements: 1.11, 5.9, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8_

  - [x] 7.3 Check that the MCP `drill` tool uses the Credit_Predicate and passes the flag to its child
    - The edit itself belongs to the `wiring` spec, task 7.1, because `mcpserver/linetools.py` and `mcpserver/childcmd.py` are modules of that spec (`_drill_is_credit` calls `inputs.gates_spend_credits`, and `drill_argv` appends `--confirm-credits` for a confirmed call). This task adds no edit of its own. It is done when `wiring` task 7.1 is done, and it has to be done before the drill command refuses in a released build: without it every confirmed MCP `drill` call with the `reviewer` gate would exit 2 in its child.
    - Verify by running `skeleton/tests/test_mcp_credits.py` and `test_mcp_linetools.py` after tasks 7.1 and 7.2 and `wiring` task 7.1.
    - _Requirements: 17.2_

  - [x] 7.4 Update every caller of the drill command
    - Find every caller with a search of the repository (tests, runbooks, READMEs, demo scripts, docs), not from this list alone. Known at the time of writing, and owned by this task: the engine tests that run the real drill command with the default gates or `reviewer` (`skeleton/tests/_slice_world.py`, `test_slice_drill.py`, `test_mcp_linetools.py` where its real child runs reviewer gates, `test_mcp_git_stdin.py`), `skeleton/README.md` and the root `README.md`. The callers that other specs own are updated by those specs: `test_plant_pipeline.py` (the drill step), `skeleton/redrabbit/planter/README.md` and the planter acceptance runbook by `planter` task 5.6; `apps/line/` tests, READMEs, the exhibit and `docs/driver-trials.md` (trial T5) by `line-app` group 6; the MCP tool's child by `wiring` task 7.1.
    - Each call that uses the default gates or `reviewer` passes `--confirm-credits` (a test passes it together with its Stand_In; the Stand_In does not stand for the flag); each call that needs no `kiro-cli` names `--gates examples full` instead.
    - Document `--confirm-credits` and exit code 2 for the refusal in `skeleton/README.md` (arguments, exit codes), next to the `plant` rule.
    - _Requirements: 1.11, 16.1, 17.11_

  - [x] 7.5 Write the credits tests
    - Create `skeleton/tests/test_slice_credits.py` with real temporary repositories under the system temp directory and the `VERDICT_STANDIN`; no test starts `kiro-cli`.
    - **Property 17: An unconfirmed credit spend starts nothing and writes nothing** with `@settings(max_examples=10, deadline=None)` (it calls git); the predicate half (every list of distinct gate names, `linetools._drill_is_credit` agrees) is pure and runs at 100 examples.
    - Example tests of Requirement 17.9: default gates with no flag (exit 2, Credit_Plan names `reviewer`, ends with the Credits_Line, launch marker absent, one worktree, empty live list, no Out_Folder); `--gates reviewer`; `--reviewer-agent` with no flag; `--gates examples full` without the flag (runs, marker absent); default gates with the flag (runs, Stand_In started); `--gates examples full --confirm-credits`; a faulty input with no flag (the input message, no plan); no bypass (standard input closed or `y`, environment variables `1`, `true`, `yes`, `--kiro-cli <Stand_In>`).
    - Scan test: every `GATE_NAMES` entry outside `CREDIT_GATES` is a key of `gate.PYTEST_GATES`; no `input(` call and no `os.environ` or `getenv` use in `drillcmd.py`'s credits path.
    - Add to `test_mcp_jobs.py` or `test_mcp_credits.py` the `drill_argv` cases of the design's test table.
    - **Validates: Requirements 17.1 to 17.10**
    - _Requirements: 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8, 17.9, 17.10_

  - [x] 7.6 Checkpoint - Ensure all tests pass
    - Run `skeleton/tests/test_slice_credits.py`, `test_slice_drill.py`, `test_slice_inputs.py`, `test_plant_pipeline.py`, `test_plant_drillcmd.py`, `test_mcp_*.py` and `apps/line/tests`. Ensure all tests pass, ask the user if questions arise.

## Notes

- Every property test is its own sub-task and carries its property number and the requirement clauses it validates. Test sub-tasks are not postfixed with `*` because Requirement 15.8 makes the suite hold the Hypothesis tests of `design.md`.
- Property 12 and Property 13 call git and start the stand-in, so they use `max_examples=10, deadline=None`. The other properties use `max_examples=100, deadline=None`.
- Group 7 changes `skeleton/` and is the engine half of the credits rule. The `wiring` spec (group 7), the `planter` spec (task 5.6) and the `line-app` spec (group 6) hold the parts that follow from it and run after tasks 7.1 and 7.2. Task 7.3 is a check of the `wiring` task 7.1, which edits the two MCP modules.
- Task 6.2 is the only task that starts real `kiro-cli`. It is run by the driver, never by the Kiro session, never by the test suite.
- This workflow only creates the plan. Start implementation by opening `tasks.md` and choosing "Start task".

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "1.4"] },
    { "id": 1, "tasks": ["1.5", "1.6"] },
    { "id": 2, "tasks": ["2.1", "2.2", "2.3", "3.1", "4.1"] },
    { "id": 3, "tasks": ["2.4", "2.5", "2.6", "3.2", "3.3", "4.2"] },
    { "id": 4, "tasks": ["2.7", "2.8", "3.4", "3.7", "3.11", "4.3"] },
    { "id": 5, "tasks": ["3.5", "3.8"] },
    { "id": 6, "tasks": ["3.6", "3.9"] },
    { "id": 7, "tasks": ["3.10"] },
    { "id": 8, "tasks": ["4.4"] },
    { "id": 9, "tasks": ["5.1", "5.2"] },
    { "id": 10, "tasks": ["5.3", "5.4", "5.5"] },
    { "id": 11, "tasks": ["5.6", "5.7", "5.8"] },
    { "id": 12, "tasks": ["5.9"] },
    { "id": 13, "tasks": ["6.1"] },
    { "id": 14, "tasks": ["7.1"] },
    { "id": 15, "tasks": ["7.2", "7.3"] },
    { "id": 16, "tasks": ["7.4", "7.5"] },
    { "id": 17, "tasks": ["7.6"] },
    { "id": 18, "tasks": ["6.2"] }
  ]
}
```
