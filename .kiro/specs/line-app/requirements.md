# Requirements Document

## Introduction

This spec gives Application 1, the Slice Drill, a real application package. Today `apps/line/` holds only documents, an acceptance rabbit set, an acceptance checker script and a Kiro power. Its commands (`plant`, `drill`, `render`) live in the engine, in `skeleton/redrabbit/drillcmd.py`, `rendercmd.py` and `planter/cli.py`, and are reached through `python -m redrabbit`. Guard Drill, the other application, has its own package `guarddrill` with its own entry point `python -m guarddrill` and uses the engine through its public functions.

After this spec, `apps/line/line/` is a Python package `line` with the entry point `python -m line plant|drill|render`. The package owns the Slice Drill's command-line surface, its defaults and its acceptance-run glue for `apps/line/acceptance-sample-b/` and `apps/line/acceptance-planter-sample-b/`. It runs the work by calling the engine's public functions. `python -m redrabbit ...` keeps working, and so does the Kiro power in `apps/line/power/`. The one change that reaches both comes from the `slice` spec, not from this one: the engine's `drill` command no longer starts `kiro-cli` without `--confirm-credits` (`slice` Requirement 17), and `python -m line drill` passes that rule through.

The spec adds no gate, no rabbit logic and no new engine behaviour. It edits no engine file. It depends on one engine behaviour that the `slice` spec adds (Requirement 17, built by the `slice` group 7): `drill` refuses to start `kiro-cli` without `--confirm-credits`, as `plant` already does. The Line_App owns no credit rule of its own.

### Background

- The engine registers the three commands in `replay.main` (`drillcmd.add_subparsers`, `planter.cli.add_subparsers`, `rendercmd.run_render`). `python -m redrabbit` routes `live` and `containment` itself and sends everything else to `replay.main`.
- The engine's own users of the `drillcmd` module are not only the command line. `planter/pipeline.py` and `planter/cli.py` call `drillcmd.cleanup_captured`, `drillcmd._err` and `drillcmd.check_kiro_cli`. `mcpserver/linetools.py` imports `DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME` and `HTML_NAME` from `drillcmd` and `load_record` from `rendercmd`. `skeleton/tests/test_slice_drill.py`, `test_plant_drillcmd.py` and `test_mcp_scans.py` import the module and call `replay.main`.
- The Kiro power in `apps/line/power/` holds `plugin.json`, `mcp.json`, skills and two documents. Its `mcp.json` starts the console script `redrabbit-mcp`. That server starts each drill and plant as a child process `python -m redrabbit drill` or `python -m redrabbit plant` (`mcpserver/childcmd.py`). The power therefore calls the engine's entry point and never the `line` package.
- The engine must never import an application. `apps/guarddrill/tests/test_layout_scan.py` fails when a file of `skeleton/redrabbit/` imports `apps` or any top-level name found under any folder of `apps/`, which will include `line` once the package exists. A delegation from `python -m redrabbit` to the `line` package is therefore not allowed. The delegation runs the other way: `line` calls the engine.
- The engine's `drill` command starts `kiro-cli` through its default `reviewer` gate. Under `slice` Requirement 17 it prints the plan and exits 2 unless `--confirm-credits` is given or no selected gate starts `kiro-cli`, and one engine predicate, `inputs.gates_spend_credits`, decides which gate lists spend credits. `python -m line drill` reaches the same code through `drillcmd.run_drill`, so it inherits the rule without a copy.
- `apps/line/acceptance-planter-sample-b/check_acceptance.py` is loaded by file path by `apps/line/tests/test_check_acceptance.py`, and the planter spec's runbook (`acceptance-planter-sample-b/README.md`) tells the Driver to run it as a script. Both uses must keep working.
- The existing acceptance checker takes the sample B requirements path from a fixed absolute path on one machine. The new package finds sample B from an environment variable or from the folder next to the repository root.

### Scope

In scope: the package `apps/line/line/`; its entry point and command-line surface; its defaults; the acceptance glue (the moved checker, a check of the committed rabbit set, and the builders of the acceptance command lines); `apps/line/pyproject.toml`; tests under `apps/line/tests/`; the README of `apps/line/`, of the new folders, and the command lines in the root `README.md`; the decision, recorded in `design.md`, of what moves from the engine and what stays.

Out of scope: any edit of a file under `skeleton/`; any edit of `apps/line/power/`; any change to the gates, the rabbit format, the planter or containment; running the real `kiro-cli`; the acceptance runs themselves (the Driver runs them); other specs under `.kiro/`.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **Line_App**: the new package `line` in `apps/line/line/`.
- **Line_Command**: one of the subcommands `plant`, `drill` and `render` of `python -m line`.
- **Acceptance_Command**: the subcommand `acceptance` of `python -m line`, with the actions `commands`, `check` and `set`.
- **Legacy_Entry**: `python -m redrabbit` (the function `redrabbit.replay.main`), as it exists today.
- **Legacy_Parser**: the argument parser that `replay.main` builds, with the sub-commands registered by `drillcmd.add_subparsers` and `planter.cli.add_subparsers`.
- **Engine_Call**: one call from the Line_App into an Engine function: `drillcmd.run_drill`, `planter.cli.run_plant` or `rendercmd.run_render`.
- **Engine_Namespace**: the `argparse.Namespace` that an Engine_Call takes. Its attribute names are those of the Legacy_Parser.
- **Defaults_Module**: `line/defaults.py`, the one place that holds the Slice Drill's default values.
- **Public_Engine_Name**: a name of an Engine module that does not start with an underscore, and the module itself, listed in the Allowed_Imports.
- **Allowed_Imports**: the list of Engine modules that the Line_App may import: `redrabbit.drillcmd`, `redrabbit.rendercmd`, `redrabbit.planter.cli`, `redrabbit.manifest`, `redrabbit.parser` and `redrabbit.inputs`.
- **Credits_Refusal**: the Engine's answer to a `drill` that selects a gate that starts `kiro-cli` and is not given `--confirm-credits`: the plan and the credits line on standard output, exit code 2, nothing started and nothing written (`slice` Requirement 17).
- **Usage_Error**: a command line that the Line_App refuses before any Engine_Call. Nothing is started and nothing is written.
- **Check_Script**: `apps/line/acceptance-planter-sample-b/check_acceptance.py`.
- **Rabbit_Set**: the folder `apps/line/acceptance-sample-b/`: five diffs, `rabbits.json`, `drill-record.json` and the two maps of one acceptance run.
- **Planter_Acceptance_Folder**: the folder `apps/line/acceptance-planter-sample-b/`.
- **Sample_B**: the sample repository `red-rabbit-sample-b` with the spec `retry-backoff`.
- **Finding**: one entry `{name, ok, detail}` of a check result, as the Check_Script already prints it.
- **Signoff_Line**: a line of `signoff.md` of the form `<rabbit id>: <result>, <date>, <name>`.
- **Line_Power**: the Kiro power in `apps/line/power/`.
- **Stand_In**: a small script or a replaced function that plays an Engine function or `kiro-cli` in a test. No test starts the real `kiro-cli`.

## Requirements

### Requirement 1: The package and its entry point

**User Story:** As a developer, I want `python -m line` to run the Slice Drill, so that Application 1 has an entry point of its own, as Application 2 has.

#### Acceptance Criteria

1. THE Line_App SHALL be the package `line` in `apps/line/line/`, importable when `apps/line` and `skeleton` are on `PYTHONPATH`.
2. THE Line_App SHALL provide `line/__main__.py` so that `python -m line <command>` calls `line.cli.main` with the command-line arguments and exits with its return value.
3. THE Line_App SHALL register the Line_Commands `plant`, `drill` and `render` and the Acceptance_Command `acceptance`, and `python -m line --help` SHALL list exactly these four.
4. IF no subcommand is given, THEN THE Line_App SHALL print a message that lists the subcommands to standard error and exit with code 2.
5. WHEN `-h` or `--help` is given at any level, THE Line_App SHALL print the help text and exit with code 0.
6. THE Line_App SHALL provide `apps/line/pyproject.toml` with the project name `redrabbit-line`, a dependency on `redrabbit`, `pytest` settings `pythonpath = ["."]` and `testpaths = ["tests"]`, and a package list that includes `line*` only.
7. THE Line_App SHALL NOT register `replay`, `live` or `containment`. THOSE commands SHALL stay in the Legacy_Entry, because they are shared with Guard Drill and the hardener.

### Requirement 2: Layering

**User Story:** As a maintainer, I want the Line_App to use the Engine only through its public functions, so that the Engine stays reusable and the dependency flows one way.

#### Acceptance Criteria

1. THE Line_App SHALL import from the Engine only the modules of the Allowed_Imports.
2. THE Line_App SHALL NOT import or access a name that starts with an underscore from any Engine module.
3. THE Line_App SHALL NOT import `guarddrill`, `apps` or any other application package.
4. THE Engine SHALL NOT import `line`, `apps` or `guarddrill`.
5. THE Line_App SHALL NOT run `git`, `pytest` or `kiro-cli` itself, with one exception: the Acceptance_Command reads files only and starts no process.
6. THE Line_App SHALL hold no copy of any Engine function. Where a value must equal an Engine value (a default), a test SHALL compare the two.
7. THE change set of this spec SHALL edit no file under `skeleton/`.

### Requirement 3: Parity with the Legacy_Entry

**User Story:** As an existing user, I want `python -m redrabbit drill` and `python -m line drill` to take the same options and give the same results, so that I can change the command at my own pace.

#### Acceptance Criteria

1. FOR each Line_Command, THE Line_App SHALL accept exactly the options that the Legacy_Parser accepts, with the same names, the same value types, the same required options and the same repeat and list rules. An option SHALL be spelled in full (criterion 6).
2. FOR every argument list, THE Line_App SHALL accept it if and only if the Legacy_Parser accepts it, and WHEN both accept, the Engine_Namespace that the Line_App builds SHALL equal the namespace that the Legacy_Parser builds, attribute by attribute. The one exception is an abbreviated option, which the Line_App refuses (criterion 6).
3. THE Line_App SHALL pass the Engine_Call's return value through as its own exit code, so that a Line_Command exits with the code that the same Legacy_Entry command exits with (0, 1 or 2).
4. THE Legacy_Entry SHALL be unchanged by this spec: `python -m redrabbit plant`, `drill`, `render`, `replay`, `live` and `containment` SHALL work as before, except that `drill` follows `slice` Requirement 17 (the Credits_Refusal), and the existing Engine tests SHALL pass once their `drill` calls follow that rule.
5. WHEN the same record is rendered by `python -m line render` and by `python -m redrabbit render`, THE two commands SHALL write byte-identical `promise-map.txt` and `promise-map.html`.
6. THE Line_App SHALL run every parser it owns with `allow_abbrev=False`: `LineParser` forces it, and the Check_Script parser passes it explicitly. `--confirm`, `--c` and any other option prefix SHALL NOT match `--confirm-credits` or any other option; the exact spelling is required. This is a deliberate, security-motivated divergence from the Legacy_Parser, whose own parser still accepts prefixes, so that a typo can never silently confirm a credit-spending run. The `line.cli` module wording SHALL state this exception.

### Requirement 4: The defaults

**User Story:** As a maintainer, I want the Slice Drill's defaults in one place that the app owns, so that a change of a default is one edit and a test notices drift from the Engine.

#### Acceptance Criteria

1. THE Defaults_Module SHALL define `DEFAULT_GATES` as `("examples", "full", "reviewer")`, `DEFAULT_SEEDS` as `(0,)`, `DEFAULT_KIRO_CLI` as `("kiro-cli",)` and `DEFAULT_PER_PROMISE` as `"3"`.
2. THE Defaults_Module SHALL define the output file names `RECORD_NAME` (`drill-record.json`), `TEXT_NAME` (`promise-map.txt`), `HTML_NAME` (`promise-map.html`) and `PLANTER_RECORD_NAME` (`planter-record.json`), and the exit codes `EXIT_OK` (0), `EXIT_FAILURE` (1) and `EXIT_USAGE` (2).
3. WHERE the option `--gates`, `--seeds` or `--kiro-cli` of `drill`, or `--per-promise` of `plant`, is not given, THE Line_App SHALL put the matching default of the Defaults_Module into the Engine_Namespace as a list, or as the string for `--per-promise`.
4. WHERE `--kiro-cli` of `plant` is not given, THE Line_App SHALL put `None` into the Engine_Namespace, because the Engine reads `None` as its own default prefix and an empty list as a fault, and the Legacy_Parser gives `None` too.
5. WHERE the option is given, THE Line_App SHALL put the given values into the Engine_Namespace, in the given order and without change.
6. THE Line_App SHALL put each default into the Engine_Namespace as a new list, so that a call cannot change the Defaults_Module.
7. A test SHALL compare every default and every file name of the Defaults_Module with the matching value of the Engine (`drillcmd.DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME`, `HTML_NAME`, and the defaults of the Legacy_Parser), and fail when they differ.

### Requirement 5: The drill command

**User Story:** As a developer, I want `python -m line drill` to plant one rabbit per acceptance criterion and report the map, so that I can see which of my gates reject or pass candidate changes.

#### Acceptance Criteria

1. THE drill command SHALL accept `--repo`, `--spec`, `--rabbits` and `--out` as required options (paths), `--gates` (one or more names), `--seeds` (one or more integers), `--reviewer-agent` (a path), `--kiro-cli` (one or more arguments) and `--confirm-credits` (a flag that takes no value).
2. WHEN the arguments are accepted, THE drill command SHALL build the Engine_Namespace and call `drillcmd.run_drill` once, and SHALL return its result.
3. THE drill command SHALL leave every input check (repo, spec, gates, seeds, rabbits, reviewer agent), containment, the gates, the record, the headcount and the maps to the Engine.
4. IF an Engine_Call raises an exception that the Engine does not handle, THEN THE Line_App SHALL print one line `line: error: <ExceptionType>: <message>` to standard error, print no traceback, and exit with code 1.
5. THE drill command SHALL NOT start a process of its own and SHALL NOT write a file of its own.
6. THE drill command SHALL put `confirm_credits` into the Engine_Namespace as `True` WHEN `--confirm-credits` is given and as `False` otherwise, and SHALL give the option no default value other than false and no environment variable.
7. WHERE the selected gates (the default gates WHERE `--gates` is not given) include a gate that starts `kiro-cli` and `--confirm-credits` is not given, THE drill command SHALL leave the refusal to the Engine: THE Engine returns the Credits_Refusal, and THE drill command SHALL return its exit code 2 unchanged, print nothing of its own about credits, start no process and write no file.
8. THE Line_App SHALL hold no list of gates that start `kiro-cli` and no credit rule: where it must know whether a gate list spends credits (Requirement 9.12), it SHALL ask the Engine's `inputs.gates_spend_credits`.

### Requirement 6: The plant command

**User Story:** As a developer, I want `python -m line plant` to make the rabbits for my spec, so that I do not write bugs by hand.

#### Acceptance Criteria

1. THE plant command SHALL accept `--repo`, `--spec` and `--out` as required options (paths), `--confirm-credits` and `--controls` as flags, `--per-promise` as text, `--promise` as a repeatable option and `--kiro-cli` as an option that takes zero or more arguments.
2. WHEN the arguments are accepted, THE plant command SHALL build the Engine_Namespace and call `planter.cli.run_plant` once, and SHALL return its result.
3. WHERE `--kiro-cli` is given with no argument, THE plant command SHALL pass the empty list to the Engine, so that the Engine's own message names `--kiro-cli` and the exit code is 2.
4. WHERE `--confirm-credits` is absent, THE plant command SHALL cause no `kiro-cli` start, because the Engine prints the plan and the credits line and exits with code 2 before it starts anything.
5. IF the Engine package `redrabbit.planter` is not installed, THEN THE plant command SHALL print a message that says so to standard error and exit with code 1, and any other import failure SHALL be raised.
6. THE plant command SHALL import `planter.cli` only when it runs, so that `drill` and `render` work without it.

### Requirement 7: The render command

**User Story:** As a developer, I want `python -m line render` to write the maps again from a stored record, so that I can read an old drill without running it again.

#### Acceptance Criteria

1. THE render command SHALL accept `--record` and `--out` as required options (paths).
2. WHEN the arguments are accepted, THE render command SHALL build the Engine_Namespace and call `rendercmd.run_render` once, and SHALL return its result.
3. WHEN `--record` names `apps/line/acceptance-sample-b/drill-record.json`, THE render command SHALL write `promise-map.txt` and `promise-map.html` to `--out` and exit with code 0.
4. IF `--record` names a file that is not a drill record, THEN THE render command SHALL exit with code 2 and the Engine's message, and write no map.

### Requirement 8: Errors and exit codes

**User Story:** As a user, I want a refused command line to say why in one line and never show a traceback.

#### Acceptance Criteria

1. IF the argument parser refuses an argument list (unknown option, missing required option, a value of the wrong type, an unknown subcommand), THEN THE Line_App SHALL print the usage of the failing command and one line `line: error: <reason>` to standard error, make no Engine_Call and exit with code 2.
2. THE Line_App SHALL use the exit codes 0 (done), 1 (failure) and 2 (refused command line) only.
3. WHEN an Engine_Call returns an integer, THE Line_App SHALL return that integer unchanged.
4. THE Line_App SHALL NOT swallow `KeyboardInterrupt`.
5. THE Line_App SHALL write error and usage text to standard error and the Engine's results to standard output, as the Engine does.

### Requirement 9: The acceptance glue

**User Story:** As the Driver, I want the acceptance runs on sample B to have code that belongs to the Slice Drill, so that the checker is tested as part of the app and the runbook command lines are generated, not copied by hand.

#### Acceptance Criteria

1. THE Line_App SHALL hold the logic of the Check_Script in `line/acceptance.py`: `parse_signoff`, `findings`, `render` and the file reading, with the same results as the Check_Script gave before this spec.
2. THE Check_Script SHALL remain at its path, SHALL be runnable as `python apps/line/acceptance-planter-sample-b/check_acceptance.py ...` with the same options and exit codes, and SHALL expose `findings`, `parse_signoff`, `render` and `main`, so that `apps/line/tests/test_check_acceptance.py` passes unchanged.
3. THE Check_Script SHALL hold no logic of its own beyond adding `apps/line` to the module search path and forwarding to `line.acceptance`.
4. THE Acceptance_Command SHALL provide the action `check`, with the options of the Check_Script, and the action `check` SHALL give the same findings, text and exit code as the Check_Script for the same inputs.
5. WHERE `--requirements` is not given, THE `check` action SHALL read the requirements file of the spec `retry-backoff` from the Sample_B folder, found from the environment variable `RED_RABBIT_SAMPLE_B` after trimming surrounding whitespace when its value is non-empty, and otherwise from the folder `red-rabbit-sample-b` next to the repository root only in a verified source checkout. Outside a source checkout, `check` SHALL require explicit `--plant-dir` and `--drill-dir`, plus `--requirements` or a non-empty `RED_RABBIT_SAMPLE_B`; `--signoff` SHALL remain optional. Missing source-only defaults SHALL produce one standard-error line and exit 2.
6. THE Acceptance_Command SHALL provide the action `set`, which checks the committed Rabbit_Set in a verified source checkout (or the folder named by `--folder`) without git and without any process, and prints one Finding per line and `RABBIT SET PASSED` or `RABBIT SET FAILED`. It SHALL exit with 0 when every Finding is ok, 1 when one is not (including a manifest rejected by `parse_manifest`) and 2 with one standard-error line when an input cannot be read, the drill record has malformed or structurally invalid JSON, JSON nesting exceeds the decoder limit, or `--folder` is absent outside a verified source checkout.
7. THE `set` action SHALL check that `rabbits.json` is accepted by `manifest.parse_manifest` against the diff file names and the criterion ids of the folder's `drill-record.json`, that every diff holds no carriage return, that the ids of the recorded rabbits equal the diff names without `.diff`, that each recorded patch equals the text of its diff, and that `planted_count` equals the number of rabbits.
8. THE Acceptance_Command SHALL provide the action `commands`, which prints the runbook commands for Sample_B (the canary, the plant run, the drill run on the planted rabbits, the check run and the drill run on the Rabbit_Set), each beginning with the argv `python -m line`, built from the repository paths and `--sample-b`, `--plant-out` and `--drill-out`. The check command SHALL use `--plant-dir` and `--drill-dir` equal to those output folders and `--requirements` from the selected Sample_B spec. Windows output SHALL be JSON argument arrays; other platforms SHALL use quoted POSIX shell text. Outside a verified source checkout, `commands` SHALL require Sample_B from `--sample-b` or `RED_RABBIT_SAMPLE_B`, plus explicit plant/drill output folders, and SHALL print a literal rabbit-folder placeholder for the sample-set drill. Missing source-only defaults SHALL produce one standard-error line and exit 2. THE action `commands` SHALL expose `--signoff <file>` and SHALL pass the selected file through `acceptance_commands` and `check_argv` into the printed `check` argv; a relative explicit path SHALL be made absolute at command generation. Without a selection, THE builder SHALL use `REPO_ROOT / SIGNOFF_REL`, exactly the source-anchored default of `acceptance check`, and SHALL NOT guess a sign-off from the plant or drill folders. Outside a source checkout, an absent selection SHALL remain absent, matching the checker's unsigned default, and an explicit selection SHALL still work there. These guarantees concern file selection; they do not certify the freshness of file contents.
9. THE command builders SHALL return each command as a list of non-empty strings. Path options SHALL preserve leading dashes and shell metacharacters through `--option=value`. Decoding Windows JSON or splitting POSIX shell text SHALL recover the original argv exactly, including literal placeholders; after replacing exit-code placeholders, the Line_App's own parser SHALL return the supplied paths.
10. THE Acceptance_Command SHALL start no process, SHALL write no file and SHALL start no `kiro-cli`.
11. THE `signoff.md` rule SHALL be unchanged: only a Signoff_Line signed by `Maintainer` with a date counts, and only the result `real bug` claims a hole.
12. WHERE a printed drill command line names gates for which the Engine's `inputs.gates_spend_credits` is true (the default gates WHERE the line has no `--gates`), THE builders SHALL include `--confirm-credits` in that line, and WHERE the named gates start no `kiro-cli` (the drill of the Rabbit_Set with `--gates examples full`), THE builders SHALL NOT include it. The builders SHALL decide with the Engine predicate and SHALL NOT hold their own gate list for it.
13. WHEN the Driver runs a command line that the action `commands` printed, with its placeholders filled in, THE line SHALL NOT exit with code 2 for want of `--confirm-credits`.
14. THE sign-off reader SHALL ignore a line longer than 4096 characters, SHALL accept an optional `-` or `*` bullet, a rabbit id that starts with a letter or digit and goes on with letters, digits, `.`, `_` or `-`, one of the results `real bug`, `equivalent mutant` or `wrong clause`, a date-shaped text of four, two and two digits joined by `-` (only the shape is checked, so `2026-02-31` counts), and a name; and SHALL count the line only WHEN the name, with trailing whitespace removed, equals `maintainer` ignoring case. A later line for the same id replaces an earlier one.
15. THE findings SHALL hold, in this order, the checks `plant exit code`, `drill exit code` (each ok only for exit code 0, and not ok with the detail `exit code not given` when absent), at least 6 rabbits with distinct patch ids (counted over the planter's rabbits that the drill record gives a patch id, with the ids that the drill record lacks named in the detail), at least 2 rabbits that ESCAPED the `examples` gate, at least 1 that ESCAPED the `full` gate (a rabbit escapes a gate only WHEN every recorded seed of that gate says ESCAPED and at least one seed exists), that every Clause_Quote is a non-empty substring of the text of its Promise (and that at least one rabbit exists), and that at least one path under `.kiro/red-rabbit/` (after turning `\` into `/`) is among the deleted paths of the witness strip. `ok` SHALL be true only WHEN every check is ok; `escapes` SHALL list, in planter order, each rabbit with the sorted gates it escaped and its sign-off (`unsigned` by default); `holes` SHALL list the escapes whose sign-off is `real bug`.
16. THE rendered findings SHALL print one `PASS` or `FAIL` line for each check as `<PASS|FAIL>  <name>: <detail>`, an empty line, `Escapes (<n>):` with one line for each escape, the `Holes claimed (real bug sign-off):` line (`none` when empty), an empty line and `ACCEPTANCE PASSED` or `ACCEPTANCE FAILED`.
17. THE record reader SHALL refuse a record whose top level is not an object, whose JSON nesting is too deep for the decoder, or whose planter, drill or answer fields do not have the expected type (a rabbit id, promise id, quote, gate or verdict that is not text, a duplicate planter rabbit id, a patch id that is neither text nor null, a witness strip that is neither an object nor null, a deleted path that is not text), each as `ValueError` with the field path; `check` and `set` SHALL print every such refusal and every `OSError` as one standard-error line, with line breaks of the message replaced by spaces, and exit with 2. The `check` action SHALL write its standard output as UTF-8 with replacement; the `set` and `commands` actions SHALL leave the encoding of standard output as they find it.
18. THE `set` action SHALL produce its five Findings in the order: the manifest fits the diff files and the recorded criteria (with the `parse_manifest` message as the detail on refusal), every diff holds LF only (and at least one diff exists), the recorded rabbit ids equal the diff names (each name that the `*.diff` match returns, without its last five characters, so that `r.DIFF`, which the match returns on Windows, gives `r`), each recorded patch equals its diff file decoded as UTF-8 (an undecodable or missing diff differs), and `planted_count` is an integer, not a boolean, equal to the number of manifest entries (or of diff files when the manifest was refused).
19. THE command builders SHALL print the paths with forward slashes, SHALL keep the folder placeholder `<folder>` and the exit-code placeholder `<code>` literal, and SHALL write each command as the argv `python -m line ...`; the module SHALL read `sys.platform` at call time, so that the Windows form can be tested on any platform.
20. THE `set` renderer SHALL format every Finding row, in order, before it reads the overall result, so that a malformed Finding fails on the first row that lacks a key. THE `acceptance` dispatcher SHALL compare the parsed action by equality: `commands` and `check` run their own actions and any other value, hashable or not, runs `set`.
21. THE check command builder SHALL turn its path options into --option=value words in the order plant directory, drill directory, requirements, sign-off, and SHALL convert each option only when its turn comes: for a plant directory that is not a path (an integer) and a sign-off value that is not a path (a list), the TypeError names the plant directory's type (int), as the sign-off value is still unconverted.
22. THE commands action SHALL build every command line first, then print the heading <label>: and the indented command of each step in turn, so that the lines printed before a command that cannot be encoded for the standard output stay printed.

### Requirement 10: The Kiro power keeps working

**User Story:** As a Kiro user who installed the Line_Power, I want it to keep working, so that this change costs me nothing.

#### Acceptance Criteria

1. THE change set SHALL edit no file under `apps/line/power/`.
2. THE `mcp.json` of the Line_Power SHALL still start the console script `redrabbit-mcp`, and THE Engine's child command builders SHALL still start `python -m redrabbit drill` and `python -m redrabbit plant`.
3. A test SHALL read `apps/line/power/mcp.json`, the Engine's `childcmd.py` and the Engine's `[project.scripts]` and fail when the power no longer reaches an Engine entry point that exists.
4. THE README of `apps/line/` SHALL state that the power calls the Engine entry point and that `python -m line` is the app's own command line for the same work.

### Requirement 11: Documentation

**User Story:** As a new reader, I want every folder to say what it holds and every command line in the READMEs to be the one that works.

#### Acceptance Criteria

1. THE README of `apps/line/` SHALL describe the package, the three commands, the Acceptance_Command, the folder contents and the layering, and SHALL show `python -m line plant|drill|render` command lines.
2. THE root `README.md` SHALL show `python -m line drill` and `python -m line render` in "Run the slice drill", set `PYTHONPATH` to include `apps/line`, name the Legacy_Entry as an equal alternative, and list `python -m line plant`.
3. EVERY new folder (`apps/line/line/`) SHALL have its own `README.md`, and `apps/line/tests/` SHALL have one.
4. A test SHALL check that each `python -m line <command>` line of the two READMEs names a registered subcommand and only options that the Line_App's parser accepts for it.
5. EVERY `python -m line drill` line of the READMEs that uses the default gates or the `reviewer` gate SHALL include `--confirm-credits`, and a test SHALL check it with the Engine predicate, so that no documented command exits with code 2 for want of the flag.

### Requirement 12: Tests

**User Story:** As a maintainer, I want the new package covered by offline tests, so that the Driver is not the first to find a fault.

#### Acceptance Criteria

1. THE tests of the Line_App SHALL be in `apps/line/tests/`, in files whose names start with `test_line_`, so that they do not collide with the file names of other test folders.
2. THE tests SHALL start no `kiro-cli`, SHALL use temporary folders under the system temporary directory and SHALL NOT create a worktree inside the repository or under OneDrive.
3. EVERY Hypothesis test that calls git, a hook or pytest SHALL use `@settings(max_examples=10, deadline=None)`, and every other Hypothesis test SHALL use at least 100 examples with `deadline=None`.
4. EVERY `open()` in the Line_App and in its tests SHALL pass `encoding="utf-8"`, no subprocess SHALL use `shell=True`, and every subprocess SHALL use an argument list with `encoding="utf-8", errors="replace"`.
5. THE tests SHALL include the properties that the design names (Properties 1 to 9), each marked with a comment `Feature: line-app, Property <n>: <title>`.
6. THE existing tests in `skeleton/tests/test_drillcmd*.py` (that is, the tests that import `drillcmd`: `test_slice_drill.py`, `test_plant_drillcmd.py`, `test_mcp_scans.py`), `apps/line/tests/test_check_acceptance.py` and `apps/line/tests/test_exhibit_cachetools.py` SHALL pass.
7. THE tests SHALL hold example tests that the drill command passes the Credits_Refusal through: with the default gates and no `--confirm-credits` against a real temporary repository and a Stand_In as `--kiro-cli`, `python -m line drill` returns 2, prints the plan and the credits line, leaves the Stand_In launch marker absent and writes no folder and no file; with `--confirm-credits` the Stand_In is started and the drill runs as before; with `--gates examples full` and no flag the drill runs and the marker stays absent; and `python -m line drill` and `python -m redrabbit drill` give the same exit code and the same plan text for the same arguments.
