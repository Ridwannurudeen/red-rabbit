# Design Document

## Overview

The Slice Drill gets its own package, `line`, in `apps/line/line/`, with the entry point `python -m line plant|drill|render` and the extra command `acceptance`. The package owns what is specific to the Slice Drill: its command-line surface, its defaults and the glue for its two acceptance folders. It does the work by calling three public Engine functions: `drillcmd.run_drill`, `planter.cli.run_plant` and `rendercmd.run_render`. This is how `guarddrill` uses the Engine: the app builds its own parser, checks its own arguments, and calls Engine functions.

This spec edits no Engine file. `python -m redrabbit ...` is the same code as before, except for one change that the `slice` spec makes (Requirement 17): `drill` refuses to start `kiro-cli` without `--confirm-credits`, as `plant` does. The Line_App inherits that rule by calling `drillcmd.run_drill`, which is the parity the Line_App already has by construction. The Engine tests, the MCP server (`wiring` task 7.1) and the planter tests (`planter` task 5.6) are updated by their own specs to follow the rule.

### Design decisions

- **The delegation runs from the app to the Engine, never the other way.** The prompt that started this spec allows "a thin delegation" from `python -m redrabbit` to the app. It cannot be built: `apps/guarddrill/tests/test_layout_scan.py::test_skeleton_does_not_import_apps_or_guarddrill` fails when any file of `skeleton/redrabbit/` imports a top-level name found in any folder of `apps/`, and `line` becomes one. The Engine also has to run alone (the planter, the MCP server and the hardener are Engine code and must work with no app installed). So `python -m redrabbit drill` stays the Engine's own code path, and `python -m line drill` calls that same code. Nothing is duplicated.
- **Move only what no Engine consumer uses.** A module moves into the app only when the Slice Drill is its only user. Every Engine module that the planter, the MCP server, the hardener, Guard Drill or an Engine test uses stays. See "What moves and what stays".
- **The app parses, the Engine validates.** The app owns the argument parser and the defaults. Input validation (repo, spec, gates, seeds, rabbits, reviewer agent, `--per-promise`, `--promise`, `--kiro-cli`) stays in the Engine's `inputs`, `manifest` and `planter.cli`, because the MCP server and the planter reach the same checks through the same functions, and a second copy would drift.
- **Parity is a tested property, not a promise.** A property test builds random argument lists and compares the app's parser with the Legacy_Parser (Property 1). A second test compares every default with its Engine value (Requirement 4.6). The app is stricter than the Engine's parser on option prefixes only: every app parser runs with `allow_abbrev=False`, so `--confirm` or `--c` never matches `--confirm-credits` (Requirement 3.6).
- **The Check_Script stays as a thin file.** `test_check_acceptance.py` loads it by path and the planter runbook runs it as a script, so the file stays and forwards to `line.acceptance`.
- **Usage errors are one line.** As in Guard Drill, the parser raises `UsageError` instead of exiting, and `main` prints the usage and `line: error: <reason>` and returns 2.

### Research summary

| Finding | Source | Consequence |
|---|---|---|
| `replay.main` builds the parser, registers `drillcmd.add_subparsers` and `planter.cli.add_subparsers`, and dispatches to `drillcmd.run_drill`, `planter.cli.run_plant` and `rendercmd.run_render`. | `skeleton/redrabbit/replay.py` | These three functions are the whole public surface the app needs. Each takes an `argparse.Namespace`. |
| `drillcmd.run_drill` already maps `InputError` to 2, `ContainmentError` and `HeadcountError` to 1, and `execute` maps every failure it knows to 1. | `drillcmd.py` | The app needs no exit-code logic. It passes the integer through and catches only what the Engine lets escape. |
| `drillcmd.run_drill` will, under `slice` Requirement 17, call `prepare`, print the plan and return 2 when `inputs.gates_spend_credits(plan.gates)` is true and `plan.confirm_credits` is false, as `planter.cli.run_plant` does with `confirm_credits`. The decision lives in the Engine and reads the Namespace attribute `confirm_credits`. | `drillcmd.py`, `planter/cli.py`, `slice` design | The app only has to register `--confirm-credits` on `drill` and copy it into the Namespace. It adds no credit logic, and a call with the attribute missing is read by the Engine as "not confirmed". |
| The planter reads the same `check_kiro_cli`, `_err` and `cleanup_captured` from `drillcmd`. | `planter/cli.py`, `planter/pipeline.py` | `drillcmd` is shared Engine code. It stays. |
| `mcpserver/linetools.py` imports four constants from `drillcmd` and `load_record` from `rendercmd`. `childcmd.py` starts `python -m redrabbit drill` and `plant`. | `mcpserver/` | The Line_Power depends on the Engine entry point. It stays and the app is not on its path. |
| `skeleton/tests/test_mcp_scans.py::test_drillcmd_constants_exist` pins `DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME` and `HTML_NAME` on `drillcmd`. | test file | Those names stay on `drillcmd`. The app holds its own copies and a parity test. |
| `test_check_acceptance.py` loads `acceptance-planter-sample-b/check_acceptance.py` by path and uses `findings`, `parse_signoff` and `render`. | test file | The script stays and re-exports those names. |
| The Check_Script reads an absolute sample B path baked into the file. | `check_acceptance.py` | `line.acceptance` takes sample B from `RED_RABBIT_SAMPLE_B`, else the folder next to the repository root, which is where the old path pointed on the Driver's machine. No user path is written into the package. |
| The Rabbit_Set holds a record whose `rabbits[].patch` should equal each diff file, whose `criteria` hold the ids of the spec and whose `planted_count` is 5. | `acceptance-sample-b/` | The `set` action can verify the committed folder with no git and no process. |

## Architecture

```mermaid
flowchart TD
    M["python -m line"] --> CLI["line.cli.main"]
    CLI --> P["LineParser (raises UsageError)"]
    P -->|plant| NS1["plant_namespace + defaults"]
    P -->|drill| NS2["drill_namespace + defaults"]
    P -->|render| NS3["render_namespace"]
    P -->|acceptance| ACC["line.acceptance"]
    NS1 --> CMD["line.commands"]
    NS2 --> CMD
    NS3 --> CMD
    CMD -->|run_plant| PL["redrabbit.planter.cli.run_plant"]
    CMD -->|run_drill| DR["redrabbit.drillcmd.run_drill"]
    CMD -->|run_render| RE["redrabbit.rendercmd.run_render"]
    ACC -->|parse_manifest| MA["redrabbit.manifest"]
    ACC -->|parse_requirements| PA["redrabbit.parser"]

    L["python -m redrabbit"] --> RM["redrabbit.replay.main (unchanged)"]
    RM --> DR
    RM --> PL
    RM --> RE
    MCP["redrabbit-mcp (Line_Power)"] -->|child process| L
    CS["check_acceptance.py (script)"] --> ACC
```

The left column is new. The right column is the Engine as it was. The Engine never points at the left column.

### Flow of one command

1. `line.cli.main(argv)` builds `LineParser` and parses. A refusal raises `UsageError`, and `main` prints the usage and `line: error: <reason>` and returns 2. No Engine function has been called.
2. `run` picks the command by `args.command`. For `plant`, `drill` and `render` it calls `plant_namespace`, `drill_namespace` or `render_namespace`, which apply the defaults and copy every value into a new Namespace with the Engine's attribute names.
3. `line.commands.run_*` takes that Namespace and calls the Engine function once. `run_plant` imports `planter.cli` at that moment.
4. The integer comes back as the exit code. An exception that the Engine does not handle becomes one `line: error:` line and exit code 1. `KeyboardInterrupt` is not caught.

### Dependency rule

The Line_App imports the Allowed_Imports and the standard library. `skeleton/redrabbit/` never imports `line`. `apps/line/` never imports `guarddrill` or `apps`. Scan tests enforce all three (Requirement 2). Where `apps/guarddrill/tests/test_layout_scan.py` already forbids the Engine to import any app name, it covers `line` as soon as the folder `apps/line/line/` exists.

## What moves and what stays

The rule: a unit moves into `apps/line/` only if the Slice Drill is its only user and the move breaks no Engine consumer or test. A unit that the planter, the MCP server, the hardener, Guard Drill or an Engine test reaches stays in the Engine.

| Unit | Decision | Reason |
|---|---|---|
| `drillcmd.py`: `run_drill`, `prepare`, `execute`, `DrillPlan`, `assemble_record`, `select_gates`, `skipped_ids` | **Stays.** The app calls `run_drill`. | `python -m redrabbit drill` and the MCP `drill` job run it. `skeleton/tests/test_slice_drill.py` and `test_plant_drillcmd.py` call these names through `replay.main`. Moving them means an Engine import of the app, which a scan test forbids. |
| `drillcmd.py`: `check_kiro_cli`, `cleanup_captured`, `_err` | **Stays.** | `planter/cli.py` and `planter/pipeline.py` use all three. They are shared with the planter. |
| `drillcmd.py`: `DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME`, `HTML_NAME` | **Stays**, and the app keeps its own copies in `line/defaults.py`. | `mcpserver/linetools.py` imports the four and `test_mcp_scans.py` pins them. The app copies are the Slice Drill's defaults and a test pins them to the Engine's (Requirement 4.6). A copy of a constant is safe because the test fails on drift. |
| `drillcmd.py`: `add_subparsers` (the drill and render parsers) | **Stays**; the app defines its own parser. | `replay.main` needs it for the Legacy_Entry. The app's parser is a second definition, held to the first by Property 1. |
| `rendercmd.py`: `run_render`, `load_record` | **Stays.** The app calls `run_render`. | `load_record` is used by the MCP `map` tool. |
| `planter/` (all) | **Stays.** The app calls `planter.cli.run_plant`. | The hardener reads the planter's output. The MCP `plant` tool starts it. The `test_plant_*` tests in `skeleton/tests/` cover it. |
| `replay.py`: `main`, `replay`, helpers | **Stays.** | `main` is the Legacy_Entry. `inputs`, `manifest` and the planter import `_git`, `_resolve_commit`, `_patch_id` and `_version` from it. |
| `mcpserver/linetools.py` (the Line MCP tools) | **Stays.** | The Line_Power starts `redrabbit-mcp`. The framework is shared with the Guard server, the `test_mcp_*` tests cover it, and the wiring spec fixes its layout. Moving it would change the power's command and is out of scope. It is the one unit that is Slice-Drill-only yet not moved; the reason is cost and risk to the power, not layering. |
| `apps/line/acceptance-planter-sample-b/check_acceptance.py` (the logic) | **Moves** into `line/acceptance.py`; the file stays as a thin forwarder. | It is Slice-Drill-only (planter acceptance, Requirement 17 of the planter spec) and no Engine module imports it. It needs `redrabbit.parser` only. The forwarder keeps `test_check_acceptance.py` and the runbook working. |
| Command line of `drill`, `plant`, `render` (option names, defaults, help text) | **Moves** as a second definition into `line/cli.py` and `line/defaults.py`. The Engine keeps its own for `python -m redrabbit`. | The Slice Drill's surface now has an owner in the app. The Engine's copy stays because the Legacy_Entry must run with no app. Property 1 keeps them equal. |
| Acceptance command lines of the two acceptance folders | **New in the app** (`commands` action). | They were prose in `acceptance-planter-sample-b/README.md`. Generating them from the same builders the parser test checks removes copy errors. |
| Rabbit_Set integrity (manifest, diffs, record) | **New in the app** (`set` action). | Nothing checked the committed set. It reuses `manifest.parse_manifest`. |

Alternatives that were rejected:

- *Move `drillcmd` and `rendercmd` into the app and let `replay.main` import `line`.* Breaks the layering scan, breaks the planter (it imports `drillcmd`), breaks the Engine tests that import `drillcmd` or call `replay.main drill`, and makes the Engine unusable without an app on the path.
- *Move them and leave a re-export shim in the Engine that imports from the app.* The same import in the same direction, behind a different name.
- *Copy the implementation into the app and keep the Engine copy.* Two copies of the drill flow drift, and Requirement 2.6 forbids it.

The result: no Engine code moves, because every Engine unit that the Slice Drill uses is also used by an Engine consumer. What moves is the code that was already outside the Engine (the checker) and the app-owned surface (parser, defaults, acceptance glue). A later change that gives the Line MCP tools or the planter an app home needs its own spec, because it changes the power's command and the Engine's layering.

## Components and interfaces

### `line/defaults.py`

Constants only (Requirement 4.1, 4.2). No import from the Engine.

```python
DEFAULT_GATES = ("examples", "full", "reviewer")
DEFAULT_SEEDS = (0,)
DEFAULT_KIRO_CLI = ("kiro-cli",)
DEFAULT_PER_PROMISE = "3"
RECORD_NAME = "drill-record.json"; TEXT_NAME = "promise-map.txt"
HTML_NAME = "promise-map.html"; PLANTER_RECORD_NAME = "planter-record.json"
EXIT_OK = 0; EXIT_FAILURE = 1; EXIT_USAGE = 2
```

### `line/cli.py`

```python
SUBCOMMANDS = ("plant", "drill", "render", "acceptance")

class UsageError(Exception): ...          # message, usage
class LineParser(argparse.ArgumentParser): # error() raises UsageError; forces allow_abbrev=False

def build_parser() -> LineParser
def drill_namespace(args) -> argparse.Namespace    # repo spec rabbits out gates seeds reviewer_agent kiro_cli confirm_credits
def plant_namespace(args) -> argparse.Namespace    # repo spec out confirm_credits controls per_promise promise kiro_cli
def render_namespace(args) -> argparse.Namespace   # record out
def run(argv) -> int
def main(argv=None) -> int
```

The parser declares `--confirm-credits` of `drill` as `action="store_true"` with no default but false, as the Legacy_Parser does, and `drill_namespace` copies it as `confirm_credits` (a `bool`; no environment variable, no prompt). The refusal itself is the Engine's: `run_drill` returns 2 and prints the plan, and `commands.run_drill` passes the integer through like any other (Requirement 5.7). The parser declares `--gates`, `--seeds` and `--kiro-cli` of `drill` and `--per-promise` of `plant` with `default=None`. The `*_namespace` functions replace `None` with a new list of the default (a string for `--per-promise`). This keeps the defaults in one module and makes "option absent" visible to a test. For `plant`, `--kiro-cli` takes `nargs="*"` and stays `None` when absent, as in the Legacy_Parser: the Engine turns `None` into its own `("kiro-cli",)` and an empty list into a message that names the option.

`main` prints the failing parser's `usage` and one `line: error: <reason>` line for a `UsageError` and returns 2. The command and acceptance-action subparsers are required. `SystemExit` keeps an integer code unchanged, maps `None` to 0 and maps any other value to 1. `KeyboardInterrupt` propagates.

### `line/commands.py`

```python
def run_drill(namespace: argparse.Namespace) -> int     # drillcmd.run_drill(namespace)
def run_plant(namespace: argparse.Namespace) -> int     # planter.cli.run_plant(namespace)
def run_render(namespace: argparse.Namespace) -> int    # rendercmd.run_render(namespace)
```

`cli.run` builds the Engine_Namespace with `drill_namespace`, `plant_namespace` or `render_namespace` and passes it in. Each function wraps the Engine_Call in one helper, `_guarded(call)`, that returns the integer, converts an unhandled `Exception` into one `line: error: <Type>: <message>` line and code 1, and lets `BaseException` through. `run_plant` imports `redrabbit.planter.cli` inside the function. A `ModuleNotFoundError` whose `name` is `redrabbit.planter` or `redrabbit.planter.cli` gives a message and code 1, as `drillcmd._load_not_tested` treats the same optional package.

### `line/acceptance.py`

Pure functions carried over unchanged in behaviour:

- `parse_signoff(text) -> dict[str, str]`, `findings(planter_record, drill_record, requirements_text, *, plant_exit, drill_exit, signoff_text) -> dict`, `render(result) -> str`.
- `check_main(argv, default_dir) -> int`: the former `main`, with `default_dir` as the folder for the `plant`, `drill` and `signoff.md` defaults. The Check_Script passes its own folder.

New functions:

- `sample_b_folder() -> Path`: trim surrounding whitespace from `RED_RABBIT_SAMPLE_B`; use its non-empty value, otherwise use `<repo root>/../red-rabbit-sample-b` only in a verified source checkout. Outside a source checkout, require `--sample-b` for `commands`, or `--requirements` for `check`, unless the environment variable supplies Sample_B.
- `check_sample_set(folder) -> list[Finding]` and `render_set(findings) -> str`, `run_set(args) -> int` (Requirement 9.6, 9.7). A `Finding` is the dict `{"name", "ok", "detail"}`. `run_set` takes a parsed Namespace. An unreadable input, malformed/structurally invalid drill-record JSON, or JSON nesting beyond the decoder limit raises `OSError`/`ValueError`, which `run_set` turns into one standard-error line and code 2. Other manifests rejected by `parse_manifest` remain a failed Finding and exit 1. Outside a verified source checkout, `--folder` is required.
- Command builders returning `list[str]`: `canary_argv`, `plant_argv`, `drill_argv`, `check_argv`, `sample_set_drill_argv`, and `acceptance_commands(sample_b, plant_out, drill_out) -> dict[str, list[str]]` in the runbook order (`canary`, `plant`, `drill`, `check`, `sample-set-drill`). Every list starts `python -m line`. `drill_argv` names the default gates (it has no `--gates`) and `sample_set_drill_argv` names `--gates examples full`. Each builder asks `inputs.gates_spend_credits` for the gates its line uses (`DEFAULT_GATES` when it names none) and appends `--confirm-credits` exactly when the answer is true, so `drill_argv` carries the flag and `sample_set_drill_argv` does not (Requirement 9.12). `redrabbit.inputs` is an Allowed_Import. The check builder receives the same plant and drill folders as the corresponding run builders, plus the requirements file under the selected Sample_B spec. Path options use `--option=value` so leading dashes stay literal. `run_commands(args) -> int` takes a parsed Namespace and prints each labelled command as a JSON argument array on Windows or a quoted POSIX shell command elsewhere. Placeholders are preserved as literal argument strings. Outside a verified source checkout, require explicit plant/drill output folders and use a rabbit-folder placeholder for the sample-set drill. Both `acceptance_commands` and `check_argv` receive the optional selected sign-off file, and the `commands` action exposes `--signoff`. A relative explicit path becomes absolute at command generation. Without a selection the builder uses `REPO_ROOT / SIGNOFF_REL`, the source-anchored default of `acceptance check`, and never guesses a sign-off from the plant or drill folders; outside a source checkout an absent selection stays absent, and an explicit selection still works.
- `add_acceptance_parser(sub)`: registers `acceptance commands|check|set`. `cli.build_parser` calls it, so `acceptance.py` holds its own option definitions and `cli.py` stays short.

`line/acceptance.py` keeps its public names and result shapes (Requirements 9.14 to 9.19): `findings` returns `ok`, `checks`, `rabbit_count`, `distinct_patch_ids`, `escapes` and `holes`, each check as `{name, ok, detail}`; `check_sample_set` returns a list of such checks; the builders return argv lists. `_shell_text` and the module attribute `sys` are used by the tests and stay.

### `acceptance-planter-sample-b/check_acceptance.py`

```python
from line.acceptance import findings, parse_signoff, render   # after adding apps/line to sys.path
def main(argv=None): return check_main(argv, default_dir=Path(__file__).resolve().parent)
```

### `apps/line/pyproject.toml`

Same shape as `apps/guarddrill/pyproject.toml`: name `redrabbit-line`, `dependencies = ["redrabbit"]`, `include = ["line*"]`, pytest `pythonpath = ["."]`, `testpaths = ["tests"]`. No console script: `python -m line` is the entry point, and the MCP console script stays `redrabbit-mcp`.

## Data models

No new file format and no new record. The app reads `drill-record.json`, `planter-record.json` and `rabbits.json` as the Engine writes them, as plain JSON. `check_sample_set` reads these keys only: record `criteria[].id`, `rabbits[].rabbit_id`, `rabbits[].patch`, `planted_count`; manifest `rabbits[]`.

## Error handling

| Fault | Where | Result |
|---|---|---|
| Unknown option, abbreviated option (the exact spelling is required), missing required option, bad integer, unknown subcommand | `LineParser.error` | `UsageError`; usage and `line: error: ...`; exit 2; no Engine call |
| Any input fault the Engine checks | Engine (`InputError`) | The Engine prints `error: ...` and returns 2; the app returns 2 |
| A `drill` that selects a gate that starts `kiro-cli` without `--confirm-credits` | Engine (`drillcmd.run_drill`) | The Engine prints the plan and the credits line and returns 2; the app returns 2; nothing started, nothing written |
| Containment, headcount, cleanup fault | Engine | Engine returns 1; the app returns 1 |
| `redrabbit.planter` missing | `commands.run_plant` | one line, exit 1 |
| An exception the Engine lets escape | `commands._guarded` | `line: error: <Type>: <msg>`, exit 1, no traceback |
| `acceptance check` cannot read an input, receives malformed/structurally invalid record JSON, or lacks a required source-only default | `run_check` (also through `check_main`) | one standard-error line, exit 2 |
| `acceptance set` cannot read an input, receives malformed/structurally invalid drill-record JSON or excessive JSON nesting, or lacks a required source-only default | `run_set` | one standard-error line, exit 2 |
| Finding not ok | `run_check`, `run_set` | listed on standard output; exit 1 |

## Correctness properties

Each property is a Hypothesis test in `apps/line/tests/`. Pure properties use 100 examples. A property that calls git uses `max_examples=10`.

- **Property 1: Parser parity.** For every argument list built from the options of `plant`, `drill` and `render` (valid, missing, repeated, unknown and mistyped), the app's parser and the Legacy_Parser accept it together or refuse it together, and when both accept, `vars(<command>_namespace(app_args))` equals `vars(legacy_args)` minus `command`. The generated argument lists spell every option in full; an abbreviated option (`--confirm`, `--c`) is refused by the app even where the Legacy_Parser accepts it. *Validates: Requirement 3.1, 3.2, 3.6.*
- **Property 2: Defaults apply exactly when the option is absent.** For every subset of the defaulted options, an absent option gives a new list equal to its default, a given option gives the given values in order, and the Defaults_Module is unchanged afterwards. *Validates: Requirement 4.3 to 4.6.*
- **Property 3: A refused command line reaches no Engine function.** For every argument list that the parser refuses, `main` returns 2, writes `line: error:` to standard error and calls none of the three Engine functions (spies). *Validates: Requirement 8.1.*
- **Property 4: Exit codes pass through.** For every integer the Engine function returns and every command, `main` returns the same integer. For an exception that is an `Exception`, `main` returns 1, writes one `line: error:` line and no traceback. *Validates: Requirement 3.3, 5.4, 8.3.*
- **Property 5: Sign-off round trip.** For every generated set of rabbit ids, results, dates and names, `parse_signoff` of the formatted lines returns exactly the lines signed by `Maintainer` (case-insensitive), the last line for an id wins, and the template line signs nothing. *Validates: Requirement 9.1, 9.11.*
- **Property 6: Escapes are exactly the rabbits that every seed let through.** For every generated drill record (rabbits, gates, seeds, verdicts), the escapes that `findings` lists are exactly the pairs (rabbit, gate) whose answers are all `ESCAPED` for the rabbits of the planter record, `holes` is the subset with a `real bug` sign-off, and `ok` equals the conjunction of the checks. *Validates: Requirement 9.1, 9.11.*
- **Property 7: Command builders round trip.** For every generated sample B path, plant folder and drill folder, including leading dashes and shell metacharacters, each command of `acceptance_commands` is a list of non-empty strings that starts `python -m line`. Decode the emitted Windows JSON or split the quoted POSIX text to recover exactly that argv. After filling exit-code placeholders, the app's parser returns the same paths, including `check.plant_dir == plant_out`, `check.drill_dir == drill_out` and the requirements file under the selected Sample_B spec. With `--signoff <file>` the printed `check` argv names that file, and without it the argv names `REPO_ROOT / SIGNOFF_REL`. The regression compares the complete stdout, stderr and exit code of the original check with those of the decoded printed argv, from two working directories, for both a selected and a default sign-off, with distinct source, run and cwd-local contents. *Validates: Requirement 9.8, 9.9.*
- **Property 8: The Rabbit_Set check fails for every single fault.** For the committed set copied to a temporary folder and then damaged in one way (a diff deleted, a diff with a carriage return, a manifest entry removed, a patch changed in the record, `planted_count` changed), `check_sample_set` reports at least one Finding that is not ok. The undamaged copy passes. *Validates: Requirement 9.6, 9.7.*
- **Property 9: Printed drill lines confirm credits exactly when the Engine says they spend credits.** For every generated sample B path, plant folder and drill folder, and for every `drill` line of `acceptance_commands` (the lines `drill` and `sample-set-drill`), read the gates the line names with the app's parser (the default gates when the line has no `--gates`): the line holds `--confirm-credits` if and only if `inputs.gates_spend_credits` is true for those gates, and parsing the line gives `confirm_credits` true or false accordingly. The `drill` line holds the flag, and the `sample-set-drill` line does not. *Validates: Requirement 9.12, 9.13, 5.6.*

## Testing strategy

| Area | Tests |
|---|---|
| Defaults | values; equality with the Engine's constants and the Legacy_Parser defaults |
| Parser | each command's options, required options, `nargs`, `--help` exit 0, no subcommand exit 2, unknown subcommand exit 2, `UsageError` text |
| Commands | spies replace the three Engine functions: one call each, the Namespace passed, the return value, unhandled exception, `KeyboardInterrupt`, missing planter (a `None` entry in `sys.modules`) |
| Real Engine, offline | `render` of the Rabbit_Set record by the app and by `replay.main`: same bytes; `drill` with a missing repo: exit 2; `plant` with no `--confirm-credits` on a small temporary repo: plan, credits line, exit 2, no `kiro-cli` started |
| Entry point | `python -m line --help`, `python -m line render ...` and `python -m redrabbit render ...` as child processes with an argument list |
| Credits | spies: `--confirm-credits` reaches the Namespace as `confirm_credits` true, absent gives false, and the return value 2 passes through (Requirement 5.6, 5.7). Real Engine, offline: default gates and no flag on a small temporary repository with a Stand_In `--kiro-cli`: exit 2, plan and credits line on standard output, marker absent, no folder or file written; the same with the flag: the Stand_In starts; `--gates examples full` without the flag: runs, marker absent; `python -m line drill` and `python -m redrabbit drill` give the same exit code and plan text. No test starts the real `kiro-cli`. |
| Acceptance | the moved checker through `line.acceptance` and through the forwarder (same results); `RED_RABBIT_SAMPLE_B`; `check` exit codes; the committed Rabbit_Set passes; each single fault fails; command builders |
| Layering | import scans of `line/` (Allowed_Imports, no underscore names, no other app), of `skeleton/redrabbit/` (no `line`), `open()` encoding, no `shell=True`, no `kiro-cli` start |
| Power | `mcp.json` command, `childcmd` module and argument start, `[project.scripts]` entry, no power file changed by hash pin of its file list |
| Docs | every `python -m line` line of the two READMEs parses; READMEs exist |

The existing Engine test files run unchanged (Requirement 12.6). No test starts `kiro-cli`.
