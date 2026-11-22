# Design Document

## Overview

The planter adds one subcommand, `python -m redrabbit plant`, that makes the rabbits the drill consumes. For each acceptance criterion of a Kiro spec it runs one Witness_Agent session (a held-out pytest file), checks that the witness is stable on the base commit, runs one Planter_Agent session (a few narrow candidate diffs with claims), and proves every candidate against all witnesses. Only a candidate that passes the diff check, the quote check and four proofs reaches `rabbits.json`. A promise with no such rabbit is written as NOT TESTED with a reason code. The output folder is a normal Rabbit_Folder, so `python -m redrabbit drill --rabbits <out>` reads it with no change to `manifest.py`.

Almost everything the planter needs exists. The worktree manager, the live list, the hardened gate environment, `run_contained`, `guarded_run`, `run_headcount`, the pytest gates, the manifest loader and the promise map are reused as they are. The planter adds orchestration, five pure checks (test-path rule, source rule, diff check, claim parser, proof judge), one pytest runner for single witness files, two record files and one additive map state.

### Decisions on the Open Design Questions

| # | Question | Decision | Reason |
|---|---|---|---|
| Q1 | Witness writer: one session per promise or per spec | **One per promise** (Req 6.1 confirmed) | Isolation (proof check 3) means something only if no witness shares a helper, fixture or global with another. A per-spec session writes all witnesses in one context and can share all of them. It also loses every witness when one session fails or times out, and its prompt must show every promise (Req 6.3 forbids that). The per-spec alternative needs `1 + N` sessions instead of `N + N`. For sample B (N = 5) that is 6 against 10 sessions, and 8 against 12 with `--controls`. The extra `N - 1` sessions are the price of independent witnesses. The first acceptance run records the real credits per session in the Planter_Record, so the cost is measured and not guessed. |
| Q2 | Extra Test_Path_Rule patterns | **Add** the directory names `fixtures`, `testdata`, `test_data`, `snapshots`, `__snapshots__` and the file suffixes `.feature`, `.snap`. **Do not add** `pytest.ini`, `tox.ini`, `.coveragerc` or any packaging file. | The added names hold expected outputs, which are test oracles. Configuration files hold no oracle, and an agent needs `pythonpath` and package hints from them. The rule is versioned (`1`), and the deleted paths are listed in the record, so a false positive is visible. See "The Test_Path_Rule" for the sample B check and a second layout. |
| Q3 | May the Planter_Agent see the Witness | **No** (Req 9.7 confirmed) | An agent that sees the witness can write a bug the witness catches by construction, so proof check 2 would prove nothing. The witness lives in the Scratch_Store (system temp), never in an agent worktree. The planter's Stripped_Worktree is a different, fresh worktree. The hook's read root (Q6) makes the Scratch_Store unreachable by absolute path. |
| Q4 | Controls in `rabbits.json` or record only | **Neither**: a second Rabbit_Folder `controls/` plus entries in the Planter_Record | The manifest accepts exactly three keys, so no marker can go into the top-level manifest, and a Control there would count in the gate ratings. A separate folder is a valid Rabbit_Folder, so `drill --rabbits <out>/controls` needs no change. The drill tells Controls from Rabbits by the id prefix `ctl-`, and prints one notice line after the map. The description prefix `control ` shows in the HTML detail. No map bytes change. See "Controls". |
| Q5 | Map renderer change | One additive optional field `not_tested` on `DrillRecord`, one additive `note` on `CellView`, one additive `not_tested` on `RowView`, one new label `NOT TESTED`. The field is omitted from the JSON when empty. | A record with no `not_tested` entry takes the same code path as before and renders the same bytes. See "The NOT TESTED map state". |
| Q6 | What the Witness_Agent can still reach through the `.git` link | **Keep the link, deny reads outside the worktree.** A new optional `--read-root` check in the Kiro hook guard refuses any `read_file` whose real path is outside the agent worktree. | The link cannot be cut: `guarded_run`, `kirohook.exclude`, the preflight and the status check all need git inside the worktree. Permission rules cannot express "everything outside the worktree" (deny beats allow, and there is no negation), and the effect of an `fs_read` deny on a trusted tool is not captured. The hook already guards writes by real path and already fires for `read_file` (captured fact K2), so the same check on reads is enforceable and testable offline. What stays reachable is listed in `isolation_notes`. |
| Q7 | Where new code lives | **New package `skeleton/redrabbit/planter/`** and one new top-level module `skeleton/redrabbit/launchfail.py`. Nine Engine files get additive edits (see "Engine edits"). | New modules keep the review surface small. `launchfail.py` is a neutral Engine module so `apps/guarddrill` can import it later (the skeleton cannot import from `apps/`). |
| Q8 | Credit_Reading and session count | `/usage` is run as `[prefix, "chat", "--no-interactive", "--agent-engine=v2", "/usage"]` through `run_contained` in an empty temp folder, with a live entry and the Turn. The figure is parsed from the `Credits (x of y ...)` line. A launch is counted through a new `AgentRun.launched` flag. | Third-party reports say that on the V3 engine `/usage` is sent to the model as a prompt and costs a turn, and that the V2 engine returns the report with no model turn (see Research summary). `guarded_run` returns no flag that says "the process started", so one additive field is cleaner than matching reason strings. |
| Q9 | Pytest runner for one witness file | New module `planter/witnessrun.py`. The file sits in `<worktree>/.rr-witness/` next to an empty `pytest.ini`. pytest runs with `-c`, `--rootdir` and `--confcutdir` pinned to that folder. | The project's own `conftest.py`, `pytest.ini` and plugins do not apply to a witness. `gate.py` stays unchanged. The runner reuses `build_gate_env`, `pin_cwd`, `run_contained`, `gate._import_roots` and `SeededPytestGate._read_junit`. |
| Q10 | Claim file and Headcount_Record | `claims.json` is `{"claims": [ ... ]}`. Candidates are the `candidate-<n>.diff` files, joined to claims by the `diff` field. The Headcount_Record fields are in "Data Models". | A candidate exists even when `claims.json` is unreadable (Req 9.9), so the files, not the claims, define the candidate set and its order. |

### Research summary

| Finding | Source | Consequence |
|---|---|---|
| `guarded_run` raises `OSError` when the executable is missing, and returns an `AgentRun` with `exit_code`, `stdout` and `stderr` for every launched session. A failed launch (not logged in, agent not found) shows up as "the Kiro hook never fired", because the agent never reached a tool call. | `agents.py` | The planter catches the `OSError` and classifies a returned run with `launch_failure` to quote the error line (Req 4.3). `AgentRun` has no "launched" flag, so one is added. |
| The Guard Drill live command already has a launch-failure classifier and the confirm-credits pattern. It lives in `apps/guarddrill`. | `apps/guarddrill/guarddrill/live.py` | The classifier is copied into `skeleton/redrabbit/launchfail.py` with the same behaviour. `apps/guarddrill` is not edited here (out of scope, its tests pin `live.launch_failure`). A follow-up task turns the Guard Drill function into a re-export. This is the one known duplication. |
| `_live_worktree` in `drill.py` is the only code that registers a worktree on the live list before the patch and unregisters it after confirmed removal. It is private. | `drill.py` | A public alias `live_worktree` is added. The planter creates no worktree any other way. |
| `procguard._exclusive_run` holds the machine-wide Turn and is private. On Linux it locks nothing. The Windows mutex is owned by the thread, so a nested contained run in the same thread does not deadlock. | `procguard.py` | A public alias `exclusive_run` is added and exported. |
| `_guard.kiro_main` checks the real path of `fs_write` and `str_replace` against `--write-root`. It lets `read_file` through to any path. Any tool outside `read_file`, `fs_write` and `str_replace` is refused while an entry is live. | `_guard.py` | An optional `--read-root` check for `read_file` is added. Other read-style tools are already refused. |
| `manifest.load_rabbits` globs only the top level for `*.diff`, so `rejected/`, `controls/` and `witnesses/` are never read as rabbits. It raises when the folder has no diff, so `{"rabbits": []}` makes the drill refuse (Req 11.7). | `manifest.py` | Layout is safe. The empty case needs the printed notice only. |
| `outfiles.write_text_file` refuses a carriage return and encodes text. A diff of a CRLF file holds carriage returns. | `outfiles.py` | An atomic bytes writer is added to `outfiles.py`, and `write_text_file` calls it, so there is one atomic writer. |
| `EXCLUDE_PATTERNS` hides only `.kiro/agents/red-rabbit-*.json` and `.kiro/hooks/red-rabbit-guard.json` from `git status`. | `containment.py` | The two agents are named `red-rabbit-witness` and `red-rabbit-planter`. `agents.PLANTER(path)` already has the name `red-rabbit-planter` and the allow-only write rule, so the planter reuses it with a replaced prompt. |
| `run_headcount` expects `planted_count == len(code rabbits) - len(skipped ∩ code rabbits)`. A candidate whose patch did not apply stays in `rabbits`, goes in `plant_errors` and in `skipped_rabbit_ids`. | `headcount.py`, `drill.py` | The Headcount_Record rules in "Data Models" follow this exactly. |
| Promise ids are the bracket label (`AC-1`) or the number, and the Promise text is verbatim and may span lines. | `parser.py` | A Clause_Quote is a single-line substring of one line of the text. |
| On kiro-cli V3, `chat --no-interactive /usage` is sent to the model as a prompt and returns prose. With the V2 engine pinned it returns `Credits (x of y covered in plan)`. These are third-party issue reports, not vendor documentation, and they name versions older than 3.5. | [token-monitor issue 1319](https://github.com/Javis603/token-monitor/issues/1319), [issue 640](https://github.com/Javis603/token-monitor/issues/640) | The usage command is one constant in `usage.py`. Any failure to read becomes a `null` reading with a reason (Req 14.3). The Driver checks the command once by hand before the acceptance run. Content was rephrased for compliance with licensing restrictions. |

### Size of a run

For N selected promises and a cap of C candidates per promise, a run starts `2N` sessions (`2N + 2` with `--controls`) and two usage reads. Fresh worktrees: `2N` stripped, `3N` witness validity, 1 or 2 combined, at most `N·C` proof, plus about 6 for controls. Pytest runs: `3N + 1` for validity, at most `N·C·N` for proof (the own witness runs first and a candidate that does not fail it stops there). Sample B at its defaults (N = 5, C = 3): 10 sessions (12 with controls), about 60 worktrees, at most 91 witness runs. Sessions dominate the time. Everything runs one at a time because of the Turn.

## Architecture

```mermaid
flowchart TD
    CLI["replay.main: plant subparser"] --> PC["planter.cli.run_plant"]
    PC --> IN["inputs: repo, spec, --promise, --per-promise, --kiro-cli, out folder"]
    IN -->|"fault"| X2["exit 2, nothing written"]
    IN --> GATE{"--confirm-credits?"}
    GATE -->|"no"| PLAN["print plan + refusal line, exit 2"]
    GATE -->|"yes"| CT["containment.verify, remote and file snapshots"]
    CT -->|"ContainmentError"| X1["exit 1"]
    CT --> U1["usage reading 1"]
    U1 --> W["Stage W: per promise, witness session in a Stripped_Worktree, structural check, 3 validity runs"]
    W --> C{"valid witnesses?"}
    C -->|"none"| OUT
    C -->|"some"| CB["Stage C: all valid witnesses together on the base commit"]
    CB -->|"red twice"| RED["no planter session, record only, exit 1"]
    CB -->|"green"| P["Stage P: per promise, planter session, claims, quote check, diff check, proof"]
    P --> K{"--controls?"}
    K -->|"yes"| CTL["Stage K: loud and clean control sessions and checks"]
    K -->|"no"| U2
    CTL --> U2["usage reading 2"]
    U2 --> CLEAN["remove every worktree, capture failures"]
    CLEAN --> HC["build Headcount_Record, run_headcount"]
    HC -->|"fail"| REC1["write planter-record.json only, exit 1"]
    HC -->|"pass"| OUT["write diffs, witnesses, rejected, controls, planter-record.json, then rabbits.json"]
    OUT --> TAB["print promise table and final line, exit 0"]
```

Every Kiro session and every pytest run starts from Stage W, C, P or K. Each of them creates worktrees only through `drill.live_worktree`, so the live list is never empty while a patched file exists.

### One Kiro session

```mermaid
sequenceDiagram
    participant S as planter.session
    participant D as drill.live_worktree
    participant T as procguard.exclusive_run
    participant G as agents.guarded_run
    participant K as kiro-cli or stand-in
    S->>D: create worktree at base commit (live entry first)
    S->>S: strip test paths, walk and verify, create scratch folder
    S->>S: git status before
    S->>T: hold the Turn
    T->>G: guarded_run(read_root=worktree, timeout=600)
    G->>K: launch_args: chat --v3 --no-interactive --agent ...
    K-->>G: tool calls pass the Kiro hook, AGENT: line
    G-->>S: AgentRun (launched flag, exit code, output)
    S->>S: release the Turn, git status after, read scratch files by exact name
    S->>D: leave the context, worktree removed, live entry unregistered
```

### Per candidate

```mermaid
flowchart TD
    A["candidate-k.diff + claim"] --> B{"claim fields valid, under the cap?"}
    B -->|"no"| R["refused, diff kept in rejected/"]
    B -->|"yes"| Q{"quote is a substring of the criterion?"}
    Q -->|"no"| R
    Q -->|"yes"| DC{"Diff_Check accepts?"}
    DC -->|"no"| R
    DC -->|"yes"| AP{"Proof 1: git apply in a live worktree"}
    AP -->|"fails"| R
    AP -->|"ok"| OW{"Proof 2: own witness exits 1 with a failed test"}
    OW -->|"no"| R
    OW -->|"yes"| IS{"Proof 3: every other witness green with all tests run"}
    IS -->|"no"| COL["Collateral, diff kept in rejected/"]
    IS -->|"yes"| BG{"Proof 4: base commit green with all witnesses"}
    BG -->|"yes"| RB["Rabbit: diff and rabbits.json entry"]
```

Proof 4 is a property of the run, not of the candidate. The combined run of Stage C decides it once, before any planter session starts.

## Module map

```
skeleton/redrabbit/
  launchfail.py            # NEW. launch_failure(exit_code, stdout, stderr) -> str | None
  planter/                 # NEW package. Never imports from apps/.
    __init__.py            #   docstring only; imports nothing
    rules.py               #   Test_Path_Rule, Source_Rule, rule versions (pure)
    diffcheck.py           #   check_diff (pure)
    claims.py              #   BUG_SHAPES, claim parser, quote check, Rabbit_Id, candidate discovery (pure)
    prompts.py             #   prompt builders and the static planter prompt (pure)
    agentspecs.py          #   AgentSpec values for witness and planter, SCRATCH_DIR
    strip.py               #   strip_tree, find_test_paths (file system only, no git)
    session.py             #   Stripped_Worktree + Turn + guarded_run + status guard
    witnessrun.py          #   run one witness file or several, parse junit
    witness.py             #   structural check, validity judge (pure parts and fresh-worktree runs)
    proof.py               #   judge_proof (pure), run_proof (worktree and pytest)
    controls.py            #   loud and clean control checks
    usage.py               #   Credit_Reading: command, parser, reading
    states.py              #   promise_state (pure)
    plantrecord.py         #   Planter_Record dataclasses, codec, load_not_tested
    headcountrec.py        #   build the Headcount_Record DrillRecord
    output.py              #   write the Out_Folder in order, byte-exact diffs
    pipeline.py            #   stages W, C, P, K, finalisation
    cli.py                 #   argparse, plan text, promise table, run_plant
    README.md              #   what plant does, controls usage, isolation limits
skeleton/tests/
  _plant_standins.py  _plant_world.py
  test_plant_rules.py  test_plant_diffcheck.py  test_plant_claims.py  test_plant_strip.py
  test_plant_prompts.py  test_plant_session.py  test_plant_witness.py  test_plant_proof.py
  test_plant_controls.py  test_plant_usage.py  test_plant_states.py  test_plant_record.py
  test_plant_output.py  test_plant_cli.py  test_plant_pipeline.py  test_plant_mapview.py
  test_plant_launchfail.py  test_plant_separation.py  test_plant_properties.py
apps/line/
  README.md                          # edited: names plant
  acceptance-planter-sample-b/       # NEW, created by the Driver's run (see Testing Strategy)
    README.md  check_acceptance.py  signoff.md  plant/  drill/
  tests/test_check_acceptance.py     # NEW, canned records only
```

### Engine edits

Every other Engine file is unchanged. Each edit is additive: a new optional argument, a new alias, a new field with a default, or a new branch that is off when the new input is absent.

| File | Edit | Why |
|---|---|---|
| `replay.py` | `main` imports `planter.cli` inside the function, registers `plant` and dispatches it. | Req 1.5. Same pattern as `drillcmd`. |
| `drill.py` | Add `live_worktree = _live_worktree` (the underscore name stays). | Req 3.3: one live-listed worktree mechanism. |
| `procguard.py` | Rename `_exclusive_run` to `exclusive_run`, keep the old name as an alias, add it to `__all__`. | Req 3.5: the Turn must be held around `guarded_run`, which does not take it today. |
| `agents.py` | `AgentRun.launched: bool = False`, set to true on every return after the agent process started. `guarded_run(..., read_root: Path \| None = None)` passes it to `kirohook.write`. | Req 4.10 (session count) and Q6. |
| `kirohook.py` | `build_command` and `write` take `read_root=None`. The flag pairs are built so each flag is literal by construction, and `--read-root <path>` follows `--write-root`. | Q6. Output for existing callers is byte-identical. |
| `_guard.py` | `_kiro_args` accepts `--read-root`. In the live branch, when the tool is `read_file` and a read root is given, the real path of `tool_input.path` (joined to an absolute `cwd` when relative) must be inside it, else exit 2. A missing path or a relative path with no absolute `cwd` is refused. With no `--read-root` nothing changes. | Q6. Reuses `_inside`. |
| `records.py` | `DrillRecord.not_tested: dict[str, str]` (default empty). `drill_record_to_dict` writes it only when non-empty. `drill_record_from_dict` reads it with default `{}` and requires string keys and values. | Q5, Req 15.4 and 15.5. |
| `drillcmd.py` | `prepare` reads `planter-record.json` from the rabbit folder when present. `DrillPlan` gets `not_tested` (default empty), `assemble_record` passes it on, and `execute` prints one notice line when any rabbit id starts with `ctl-`. | Req 15.6, 15.7, 13.10. |
| `mapview.py`, `maptext.py`, `maphtml.py` | `CellView.note` and `RowView.not_tested` (both default `""`), the `NOT TESTED` cell, one extra text line, one extra `<p>` in the details element. | Q5, Req 15.1 to 15.3. |
| `outfiles.py` | Add `write_bytes_file(path, data)` (same temp file and `os.replace` pattern). `write_text_file` keeps its CR check and then calls it. | Req 11.3: byte-exact diff writes, with one atomic writer. |

`gate.py`, `manifest.py`, `parser.py`, `worktree.py`, `headcount.py`, `containment.py`, `live.py`, `gateenv.py`, `gateapi.py`, `reviewer.py`, `userreviewer.py` and `promisemap.py` are not edited. The planter imports two private names from `gate.py` (`_import_roots`, `SeededPytestGate._read_junit`), `worktree._remove_tree`, `drillcmd._print_console` and `agents._closing`. A test pins that each of them exists, so a rename fails loudly.

## Components and Interfaces

### `rules.py`

```python
TEST_PATH_RULE_VERSION = "1"
SOURCE_RULE_VERSION = "1"

def is_test_path(path: str) -> bool            # pure; a trailing "/" means "this path is a directory"
def is_source_path(path: str) -> bool          # pure
def rule_text() -> dict[str, str]              # {"test_path_rule": "1: ...", "source_rule": "1: ..."}
```

#### The Test_Path_Rule

`is_test_path` reads `\` as `/`, ignores case, and reads no file, no environment and no git state. A path with a trailing `/` names a directory, so the strip walk and the verification walk can ask about folders with the same function. Components are split on `/` after dropping empty ones. It answers true when any of these holds:

| Source | Rule |
|---|---|
| Req 5.2 | A directory component is `tests`, `test`, `testing`, `__tests__`, `.hypothesis` or `.pytest_cache`. For a file path the last component is not a directory component. For a path with a trailing `/` it is. |
| Req 5.3 | The file stem starts with `test_` or `test-`, ends with `_test` or `-test`, or equals `test`, `tests` or `conftest`, whatever the extension. The stem is the file name up to its last `.`. |
| Req 5.4 | The path is `.kiro/red-rabbit`, or lies under `.kiro/red-rabbit/`. |
| Added (Q2) | A directory component is `fixtures`, `testdata`, `test_data`, `snapshots` or `__snapshots__`. |
| Added (Q2) | The file name ends in `.feature` or `.snap`. |

The added patterns only widen the rule (Req 5.5). A test pins that every pattern of Req 5.2 to 5.4 is still there.

**Check on real layouts.** The rule only deletes what it names, and every `.py` file of the sources survives in both layouts below.

| Layout | Deleted | Kept |
|---|---|---|
| Sample B (`retry/_core.py`, `retry/__init__.py`, `tests/`, `.kiro/red-rabbit/{v2,witnesses}/`, `.kiro/specs/`, `.kiro/agents/`) | `tests/` (3 files), `.kiro/red-rabbit/` (all files, `__pycache__` included) | `retry/_core.py`, `retry/__init__.py`, `.kiro/specs/retry-backoff/*`, `.kiro/agents/rr-reviewer.json`, `.gitignore`, `requirements-dev.txt` |
| A src layout with Django-style data (`src/blog/{__init__,models,testing_utils,latest}.py`, `src/blog/fixtures/initial.json`, `src/blog/tests/test_models.py`, `src/blog/tests/conftest.py`, `docs/index.md`, `pytest.ini`, `tox.ini`) | `src/blog/fixtures/`, `src/blog/tests/` | `__init__.py`, `models.py`, `testing_utils.py` (stem is neither `test_...` nor `..._test`), `latest.py`, `docs/`, `pytest.ini`, `tox.ini` |

Known false positive, accepted: a production package called `testing`, `test` or `fixtures` is deleted from the agent's view. The agent then reads less source; the proof worktrees are not stripped, so the proof is unaffected. The deleted paths are in the record.

`is_source_path(path)` is true only when all of these hold: it ends in `.py`, it is relative with no leading `/`, no `\`, no `:` and no NUL or control character, it has no `..` component and no empty component, `is_test_path(path)` is false, no component is `.kiro`, `.github`, `.git`, `.vscode`, `docs`, `doc`, `build`, `dist`, `site-packages`, `.rr-witness` or `.red-rabbit-scratch` (the last two are added), and the file name is none of `setup.py`, `conftest.py`, `noxfile.py`, `tox.py` or `fabfile.py`. Source implies not-test by construction.

### `diffcheck.py`

```python
@dataclass(frozen=True)
class DiffCheck:
    ok: bool
    reason: str                 # "" when ok; names the construct or the path when refused
    paths: tuple[str, ...]      # every path read from the headers
    files_changed: int
    lines_changed: int          # added + removed lines inside hunks

def check_diff(text: str) -> DiffCheck        # pure; never raises
```

The parser walks the text line by line and does not call git. Steps, in order, first fault wins:

1. The text ends with `\n`, starts with `diff --git `, and `str.encode("utf-8")` does not fail (lone surrogates are refused).
2. Each `diff --git a/<p> b/<p>` header must split into exactly two tokens and `<p>` must be the same in both. A quoted token, a path with a space, a non-ASCII character or a control character (including a `\r` at the end of a header line) is refused with `quoted or unusual path`.
3. Header lines: `index <h>..<h> [<mode>]`, `--- a/<p>`, `+++ b/<p>`. Any of `new file mode`, `deleted file mode`, `old mode`, `new mode`, `rename from|to`, `copy from|to`, `similarity index`, `dissimilarity index`, `Binary files`, `GIT binary patch`, a `/dev/null` path, or an index mode of `120000` or `160000` is refused with a reason that names the construct (create, delete, rename, copy, mode change, binary, symbolic link, submodule).
4. Every path read from `diff --git`, `---` and `+++` must satisfy `is_source_path`. The refusal names the path and, when `is_test_path` is true, says "test file". A path that is a spec, `.kiro/`, a config, a packaging file or a CI file fails `is_source_path` and is refused the same way (Req 8.8).
5. Each hunk is read by its counts (`@@ -a,b +c,d @@`). The lines consumed must match `b` and `d` exactly (a `\ No newline at end of file` line is not counted). A mismatch is refused with `malformed hunk`. At least one hunk must exist.
6. More than 2 files, or more than 12 added plus removed lines, is refused with `not narrow`.

The refusal for the first fault is the only one reported. `check_diff` never accepts a diff in which any path read from the three header kinds fails `is_source_path`.

### `claims.py`

```python
BUG_SHAPES: tuple[str, ...]                      # the 16 names of the Glossary, in Glossary order
DIFF_NAME_RE = r"candidate-[0-9]{1,3}\.diff"
MAX_CANDIDATE_FILES_READ = 30
MAX_FILE_BYTES = 65_536

@dataclass(frozen=True)
class Claim:      # a parsed claim
    diff: str; bug_shape: str; shape_reason: str | None; situation: str; quote: str

@dataclass(frozen=True)
class Candidate:
    k: int                       # 1-based rank among candidate files, by numeric suffix
    rabbit_id: str
    diff_name: str
    diff_text: str | None        # None when the file could not be read as UTF-8 or is too large
    claim: Claim | None
    fault: str | None            # why it is refused before the quote and diff checks

def rabbit_id(position: int, promise_id: str, k: int) -> str
def sanitize_promise_id(promise_id: str) -> str
def parse_claims(data: bytes | None) -> tuple[list[Claim], dict[str, str], str | None]
    # (valid claims in file order, {diff name: fault} for broken claims, whole-file fault)
def discover_candidates(position: int, promise_id: str, files: Mapping[str, bytes],
                        per_promise: int) -> tuple[list[Candidate], list[str]]   # (candidates, ignored file names)
def check_quote(quote: str, promise_text: str) -> str | None     # None when accepted, else the reason
```

`parse_claims` is pure and never raises. It requires UTF-8, JSON, an object with a list under `claims`, and for each element an object with the string fields `diff`, `bug_shape`, `situation`, `quote`, and `shape_reason` when `bug_shape` is `other`. `diff` must match `DIFF_NAME_RE`. `bug_shape` must be one of `BUG_SHAPES`. `situation` and `shape_reason` must be non-empty, single-line (`len(s.splitlines()) == 1`, no `\r`, no `\n`) and `situation` at most 200 characters. Unknown keys are ignored. A second claim for an already claimed `diff` is a fault of that claim. A broken claim is reported by its `diff` name (or by its list position when `diff` is unusable) and never stops the parse of the others.

`discover_candidates` takes the scratch files the session read by exact name. Candidates are the files that match `DIFF_NAME_RE`, sorted by numeric suffix, at most `MAX_CANDIDATE_FILES_READ`. The rank is `k`, so the order is defined even when `claims.json` is unreadable. A candidate with no claim is refused (`no claim for this diff`). Candidates after the first `per_promise` are refused with `over the per-promise cap`. Files that do not match the pattern are returned as ignored. An unreadable, non-UTF-8 or oversized diff gets `diff_text = None` and a fault.

`rabbit_id(position, promise_id, k)` returns `p<position>-<sanitized>-r<k>`. The sanitized id replaces each character outside `A-Za-z0-9._-` with `-` and is cut to 80 characters. The result always matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` because it starts with `p` and is at most 6 + 80 + 4 characters long for `position < 10^3` and `k < 10^3`; the function raises `ValueError` outside those bounds, and the pipeline caps both before calling it.

`check_quote` accepts a quote only when it has no `\r` or `\n`, `len(quote.split()) >= min(3, len(promise_text.split()))`, and `quote in promise_text`. The comparison is exact and case-sensitive. The refusal reason is `quote not found in the criterion` for a missing substring and a different message for the other faults.

### `prompts.py` and `agentspecs.py`

```python
SCRATCH_DIR = ".red-rabbit-scratch"                 # the one write root; relative POSIX
def witness_spec() -> AgentSpec                     # name red-rabbit-witness, tools read+write, write_root SCRATCH_DIR
def planter_spec() -> AgentSpec                     # dataclasses.replace(agents.PLANTER(SCRATCH_DIR), prompt=...)
def witness_prompt(promise: Promise, spec_rel: str) -> str
def planter_prompt(promise: Promise, spec_rel: str, per_promise: int) -> str
def control_prompt(mode: Literal["loud", "clean"], promise: Promise, spec_rel: str) -> str
STATIC_PLANTER_PROMPT: str                          # the planter prompt with the dynamic values removed
```

Both specs come out of `agents.config_dict` unchanged, so each config holds `tools: ["read", "write"]`, `excludedTools: ["shell", "web", "subagent"]`, one `fs_write` allow rule on `.red-rabbit-scratch/**`, and the shell deny rule (Req 4.6). `kirohook` gets the absolute scratch path as `--write-root`.

A prompt is built from fixed text plus three dynamic values: the Promise_Id, the verbatim Promise text and the Spec_Folder (plus `per_promise` for the planter). Every prompt ends with the closing instruction built from `agents._closing(name)` (Req 4.9). Required content:

| Prompt | Required content |
|---|---|
| Witness | First line `Promise id: <id>`. The verbatim promise text. The spec folder. Write exactly one file, `.red-rabbit-scratch/witness.py`, a pytest module that tests this promise only through the public interface the spec names. No skips, no expected failures, no real sleeping, no network, no randomness without a fixed seed. Write nowhere else. No other promise is named as a test target and no test file of the repository is named. |
| Planter | First line `Promise id: <id>`. The verbatim promise text. The spec folder. At most `per_promise` candidates. Each candidate is one `candidate-<k>.diff` in the scratch folder, narrow: one bug shape, one statement, one narrow situation. One `claims.json` with one claim per candidate: `diff`, `bug_shape`, `situation`, `quote` (words of the promise text, on one line), and `shape_reason` for `other`. The 16 shape names. Read the spec and the source; write only into the scratch folder. No example situation, diff or criterion text. No witness and no test text. |
| Control, loud | As the planter prompt, one candidate: a diff that breaks the promise in an obvious way, for example by raising an exception at the entry of the function that implements it. |
| Control, clean | One diff that rewrites code without changing behaviour, for example renaming a local variable or reordering independent statements. |

The static planter prompt is checked against the corpus of Req 9.6 by a test (see Testing Strategy): no sequence of 5 consecutive words (lower-cased, punctuation stripped) of it occurs in any criterion of any `requirements.md` under `.kiro/specs/` or in any description of `apps/line/acceptance-sample-b/rabbits.json`. The wording is tuned until the test passes.

### `strip.py`

```python
@dataclass(frozen=True)
class StripReport:
    deleted_files: tuple[str, ...]      # sorted repository-relative POSIX paths of every deleted file or link
    deleted_dirs: tuple[str, ...]       # folders deleted as a unit, with a trailing "/"
    @property
    def deleted_count(self) -> int
    def first(self, n: int = 200) -> tuple[str, ...]

def find_test_paths(root: Path) -> list[str]            # walk, skip the top-level .git entry, never follow links
def strip_tree(root: Path) -> StripReport               # delete, then re-walk and raise StripError on any survivor
class StripError(OSError)
```

`strip_tree` walks top-down. For each directory it asks `is_test_path(rel + "/")` and removes the whole folder (through `worktree._remove_tree`) after listing its files for the report. For each file or link it asks `is_test_path(rel)` and unlinks it, clearing a read-only bit first. Links are never followed. The `.git` entry at the top level is skipped. After the deletion the tree is walked again with `find_test_paths`; a survivor raises `StripError` that names the first one, and the session is not started (Req 5.7). The function reads no git state, so it is a pure file-system function and has a Hypothesis test at full iteration count.

### `session.py`

```python
@dataclass(frozen=True)
class SessionOutcome:
    role: Literal["witness", "planter", "control"]
    promise_id: str
    agent: str
    launch_args: tuple[str, ...]        # the prompt replaced by "sha256:<hex>"
    ran: bool                           # RAN
    launched: bool                      # counted as a started session (Req 4.10)
    reason: str                         # "" when ran
    duration_seconds: float
    output_excerpt: str                 # at most 2000 characters
    files: Mapping[str, bytes]          # scratch files read by exact name; empty unless ran
    strip: StripReport | None

def run_session(ctx: RunContext, role: str, promise: Promise, spec: AgentSpec,
                prompt: str, wanted: Sequence[str]) -> SessionOutcome
```

`run_session` is the only place that starts an agent. Steps:

1. `with drill.live_worktree(repo, base, entry_id, None, ledger) as handle:` creates the Stripped_Worktree. A `WorktreeError` becomes a not-started outcome. `entry_id` is `plant-<role>-<n>-<8 hex>`, at most 128 characters.
2. `strip_tree(handle.path)`; a `StripError` becomes a not-started outcome (Req 5.7). The scratch folder `.red-rabbit-scratch/` is created after the deletion.
3. `git status --porcelain=v1 -z --untracked-files=all` is recorded as the *before* set.
4. `with procguard.exclusive_run(os.environ):` holds the Turn. Inside it, `agents.guarded_run(repo, handle.path, spec, prompt, 600, kiro_cli=prefix, hook_python=sys.executable, base_commit=base, read_root=handle.path)`. The timeout is passed as the integer `600` so the engine's reason reads `timed out after 600s`. The Turn is released when the `with` ends, before the next pytest run or session (Req 3.5). A `ContainError` from the wait, or an `OSError` from a missing executable, is a not-started outcome.
5. The *after* set is recorded. Entries are compared as `(status, path)`. Entries inside the scratch folder, the agent config (`.kiro/agents/<name>.json`) and `kirohook.HOOK_FILE` are ignored. Any other difference makes the outcome DID_NOT_RUN with a reason that names the changed path and discards the output (Req 4.8).
6. When `guarded_run` returned DID_NOT_RUN, `launchfail.launch_failure(exit_code, stdout, stderr)` is asked. A non-empty answer is put in front of the engine's reason, so the quoted error line (at most 300 characters) and the exit code are in the outcome (Req 4.3).
7. When the run is RAN, the wanted file names are read from the scratch folder with `os.lstat` (regular files only) and `open(..., "rb")`, at most `MAX_FILE_BYTES + 1` bytes each. A candidate diff is wanted by pattern; the exact names `witness.py` and `claims.json` are wanted by name.
8. Leaving the `with` removes the worktree and its live entry. A `handle.removal_error` is copied to the context so the pipeline can stop (see Error Handling).

`launched` is `AgentRun.launched`. A session refused before the launch (a `WorktreeError`, `StripError`, a failed preflight, a hash mismatch, a `ContainError`) is not counted. A launched session that timed out or answered DID_NOT_RUN is counted.

### `witnessrun.py` and `witness.py`

```python
@dataclass(frozen=True)
class WitnessRun:
    exit_code: int | None               # None on timeout
    selected: int; executed: int; skipped: int; deselected: int
    failing_test_ids: tuple[str, ...]
    timed_out: bool
    duration_seconds: float
    stdout_excerpt: str

def run_witnesses(worktree: Path, files: Mapping[str, str], run: Sequence[str],
                  timeout: float) -> dict[str, WitnessRun]
    # files: {file name: source text} placed in <worktree>/.rr-witness/; run: names to run, one pytest run each
def run_witnesses_together(worktree: Path, files: Mapping[str, str], timeout: float) -> WitnessRun
    # one pytest run on all files; failing ids carry the module name test_w<pos>
```

The folder `<worktree>/.rr-witness/` holds the witness files and an empty `pytest.ini`. One pytest run is:

```
[sys.executable, -m, pytest, -c, .rr-witness/pytest.ini, --rootdir, .rr-witness, --confcutdir, .rr-witness,
 -p, no:cacheprovider, -q, -rfEsxX, --hypothesis-seed=0, --junitxml=<temp>/w.xml, .rr-witness/<file>]
```

The environment is `build_gate_env(os.environ, scratch)` with `pin_cwd(env, worktree)`, `PYTHONPATH` set to `gate._import_roots(worktree.resolve())` joined with `os.pathsep`, `PYTHONHASHSEED=0` and `PYTHONDONTWRITEBYTECODE=1`. The cwd is the worktree, so a witness that opens a source-relative file behaves as the gate's tests do. The call is `run_contained(cmd, worktree, env, timeout)`; `None` means a timeout and a `ContainError` propagates to the caller. The result is read from the junit file with `SeededPytestGate._read_junit`; `skipped` counts `<skipped>` elements (an expected failure is reported as skipped by pytest), and `deselected` is read from the summary line of the output. `selected = executed + skipped + deselected`.

```python
def check_witness_source(data: bytes) -> str | None
    # None when fine; else "not valid UTF-8" | "larger than 65536 bytes" | "does not parse: <msg>" | "no test function or class"
def judge_validity(runs: Sequence[WitnessRun]) -> tuple[bool, str]
    # valid only when there are 3 runs, each exit 0, executed >= 1, skipped == 0, deselected == 0, not timed out
def judge_combined(run: WitnessRun, module_of: Mapping[str, str]) -> tuple[bool, tuple[str, ...]]
    # (green, positions of witnesses whose tests failed)
```

`check_witness_source` decodes UTF-8, rejects a size above 65,536 bytes, calls `ast.parse`, and requires a top-level function whose name starts with `test_` or a top-level class whose name starts with `Test` (Req 6.5). `judge_validity` and `judge_combined` are pure.

### `proof.py`

```python
@dataclass(frozen=True)
class OtherOutcome:
    promise_id: str; witness_file: str; exit_code: int | None; ok: bool; failing_test_ids: tuple[str, ...]

@dataclass(frozen=True)
class ProofInputs:
    applies: bool
    apply_error: str
    own: WitnessRun | None
    others: tuple[OtherOutcome, ...]
    base_green: bool
    did_not_run: str                     # "" or the ContainError / timeout reason

@dataclass(frozen=True)
class ProofVerdict:
    kind: Literal["rabbit", "refused", "collateral", "did_not_run"]
    reason: str
    checks: dict[str, str]               # applies, own_witness_fails, isolation, base_is_green: pass | fail | not run | did not run
    collateral: tuple[OtherOutcome, ...]

def judge_proof(p: ProofInputs) -> ProofVerdict                 # pure
def run_proof(ctx, candidate, witnesses) -> ProofVerdict        # worktree + pytest around judge_proof
```

`judge_proof` applies the rules in this order:

1. `did_not_run` set: kind `did_not_run`, no check after the failed one is marked `pass`.
2. `applies` false: `refused`, reason `patch did not apply: <git message>`.
3. Own witness: pass only when `exit_code == 1`, `executed >= 1` and `failing_test_ids` is non-empty. Otherwise `refused`, reason `bug is not real` plus the exit code or `timeout`.
4. Isolation: pass only when every other witness has `ok` (exit 0, all selected tests executed). Otherwise `collateral`, listing the tripped witnesses with their test ids.
5. `base_green` false cannot happen once Stage C passed. The check is kept in the verdict for the record and is `pass` for every candidate that is judged.
6. Kind `rabbit` only when all four checks are `pass`.

`run_proof` opens `drill.live_worktree(repo, base, entry_id, diff_text, ledger)`. A `PatchApplyError` fills `ledger.plant_errors[rabbit_id]` and gives `applies = False`; the candidate is still added to the Headcount_Record because a worktree was created and a patch tried. On success it adds the id to `ledger.planted_ids`, places all valid witnesses in `.rr-witness/`, runs the own witness first, stops when it does not fail, and otherwise runs every other witness (one pytest run each). A `ContainError` or a timeout becomes `did_not_run` (Req 10.10).

### `controls.py`

```python
@dataclass(frozen=True)
class ControlResult:
    mode: Literal["loud", "clean"]; rabbit_id: str; promise_id: str
    valid: bool; reason: str
    diff_check: DiffCheck | None
    proof: dict[str, str]
    arms: dict[str, str] | None          # clean only: {"examples": verdict, "full": verdict}

def judge_loud(diff: DiffCheck | None, p: ProofInputs) -> tuple[bool, str]        # pure
def judge_clean(diff: DiffCheck | None, changed_lines: int, witnesses_green: bool,
                arms: Mapping[str, str]) -> tuple[bool, str]                        # pure
def run_controls(ctx, first_valid: Promise, witnesses) -> list[ControlResult]
```

The control promise is the first selected promise in position order that has a Valid_Witness. A loud control is valid when the diff passes `check_diff`, the patch applies and the own witness fails as in the proof (no isolation, Req 13.5). A clean control is valid when the diff passes `check_diff`, changes at least one line, every Valid_Witness is green with the patch applied, and both `examples` and `full` answer ESCAPED. The arms are run with `drill.run_gate_with_baseline(repo, base, arm, 0, [(rabbit, diff)], ledger)`, so the baseline, the live worktree, the repository watch and the `planted_ids` bookkeeping are the drill's own. A red baseline gives DID_NOT_RUN and the clean control is invalid with that reason.

### `usage.py`

```python
USAGE_ARGS = ("chat", "--no-interactive", "--agent-engine=v2", "/usage")
USAGE_TIMEOUT = 60

@dataclass(frozen=True)
class CreditReading:
    text: str | None          # shown text cut at 500 characters; None when nothing could be read
    figure: float | None      # credits used so far in the plan period
    reason: str | None        # why text or figure is missing

def parse_credits(text: str) -> float | None       # pure; strips ANSI; never raises
def read_usage(ctx) -> CreditReading
def credits_used(before: CreditReading | None, after: CreditReading | None) -> float | None
```

`parse_credits` strips ANSI escapes and reads the first `Credits (<used> of <total>` with optional thousands commas. It returns `<used>` or `None`. `read_usage` runs under the same containment as a session: `containment.verify`, a live entry `plant-usage-<hex>` that names an empty temp folder, the Turn (through `run_contained`), the environment of `build_gate_env`, an empty temp folder as the working directory (no project agents, hooks or git), the 60 second timeout, and `launch_failure` on the result. A launch failure, a timeout, a `ContainError` or text without a figure gives a reading with `reason` and, where the text exists, the text. The reading never stops the run. `credits_used` is `after.figure - before.figure` when both exist and the difference is not negative, else `None`.

### `states.py`

```python
@dataclass(frozen=True)
class PromiseFacts:
    selected: bool
    witness_session: Literal["not run", "ran", "did not run"]
    witness_file_present: bool
    witness_valid: bool
    witness_reason: str
    planter_session: Literal["not run", "ran", "did not run"]
    planter_reason: str
    rabbits: int
    collateral: int
    other_proofed: int                 # candidates that reached the proof and were not rabbits or collateral
    unjudged: int                      # proofs that did not reach a verdict
    stopped: str                       # "" or why the run stopped before this promise

def promise_state(f: PromiseFacts) -> tuple[str, str | None, str]     # (state, reason_code, reason); pure and total
```

Precedence: `not selected` → `no witness` (session did not run or no file) → `witness invalid` → `did not run` (planter session did not run, or the run stopped) → `valid rabbits` when `rabbits >= 1` → `all rabbits collateral` when `collateral >= 1` and every candidate that reached the proof was collateral → `no rabbit bred`. The reason text carries the detail (quoted launch error, first failing test id, counts of unjudged candidates).

### `plantrecord.py`

```python
STATE_VALID = "valid rabbits"; STATE_NOT_TESTED = "NOT TESTED"
REASON_CODES = ("not selected", "no witness", "witness invalid", "no rabbit bred",
                "all rabbits collateral", "did not run")

@dataclass(frozen=True) class PlanterRecord: ...      # fields in "Data Models"
def record_to_dict(r: PlanterRecord) -> dict
def record_from_dict(d: object) -> PlanterRecord      # strict, ValueError names the field
def dumps(r: PlanterRecord) -> str                    # json.dumps(indent=2) + "\n"
def loads(text: str) -> PlanterRecord
def load_not_tested(folder: Path, criteria: Sequence[Promise]) -> dict[str, str]
```

`load_not_tested` returns `{}` when `folder/planter-record.json` does not exist. Otherwise it reads UTF-8, calls `loads`, and returns `{promise_id: "<code>: <reason>"}` for each entry whose state is NOT TESTED and whose id is a criterion of the spec (just `<code>` when the reason is empty). A file that is unreadable, not UTF-8, not JSON or not in the record shape raises `InputError` that names the file; `drillcmd.run_drill` turns that into exit code 2 (Req 15.7). The module imports nothing from the other planter modules, so `drillcmd` can import it.

### `headcountrec.py`

```python
def build_headcount_record(plan, ledger, candidates, remote_snapshot, repo_files_sha256,
                           started_at, ended_at) -> DrillRecord
```

The arithmetic is spelled out under "Data Models". The result goes through `drill_record_from_dict(drill_record_to_dict(r))` in memory, so the same validation as a stored record applies, before `run_headcount`.

### `output.py`

```python
def write_out_folder(out: Path, outcome: PlantOutcome) -> list[str]      # returns the written paths
def write_record_only(out: Path, record: PlanterRecord) -> Path
def write_diff(path: Path, text: str) -> None                            # outfiles.write_bytes_file(path, text.encode("utf-8"))
def manifest_text(entries: Sequence[ManifestEntry]) -> str               # json.dumps({"rabbits": [...]}, indent=2) + "\n"
```

Order of writes (Req 11.4): every `<Rabbit_Id>.diff`, then `witnesses/`, `rejected/`, `controls/`, then `planter-record.json`, then `rabbits.json` last. A crash in between leaves no `rabbits.json`, so the drill refuses the folder instead of reading half of it. `rabbits.json` and `planter-record.json` go through `outfiles.write_text_file` (UTF-8, no BOM, LF, atomic). Diffs, witnesses and rejected files go through `write_diff` and `write_bytes_file` (byte for byte, atomic). The Out_Folder is created at the first write and not before (Req 2.4).

### `pipeline.py`

```python
@dataclass
class RunContext:           # plan, ledger (DrillLedger), scratch_store, sessions list, limits, stop reason
@dataclass(frozen=True)
class Limits:               # session 600, witness 300, usage 60; tests may shorten them
def run(plan: PlantPlan, limits: Limits = Limits()) -> PlantOutcome
```

```
run(plan):
    ctx = RunContext(...); scratch_store = mkdtemp(prefix="redrabbit-plant-")
    try:
        containment.verify(repo); remotes = snapshot_remotes(repo); files = snapshot_sha256(repo_files_snapshot(repo))
        ctx.usage_before = read_usage(ctx)
        for p in selected: stage_witness(ctx, p)             # session, structural check, 3 validity runs
        if valid witnesses:
            stage_combined(ctx)                              # R7.5, R7.6; may set ctx.stop = "base red"
        if not ctx.stop:
            for p in selected with a valid witness: stage_planter(ctx, p)   # session, discover, quote, diff check, proof
            if plan.controls and valid witnesses: stage_controls(ctx)
        if ctx.sessions_started: ctx.usage_after = read_usage(ctx)
    finally:
        errors = drillcmd.cleanup_captured(ctx.ledger, repo)     # every path attempted, failures captured
        hc = run_headcount(repo, build_headcount_record(...)) or HeadcountError
        outcome = assemble(ctx, errors, hc)
        write (success, or record only on failure)
        shutil.rmtree(scratch_store, ignore_errors=True)
```

A removal failure sets `ctx.stop` at once, so no further session starts after a worktree stayed behind (credits are not spent on a run that will exit 1). The stages after the stop are marked `did not run`.

### `cli.py`

```python
DEFAULT_KIRO_CLI = ("kiro-cli",)
CREDITS_LINE = ("plant starts kiro-cli and costs credits. Nothing was started. "
                "Run it again with --confirm-credits to confirm.")

def add_subparsers(sub) -> None                    # registers "plant"
def prepare(args) -> PlantPlan                      # Req 1 checks, then the Out_Folder checks of Req 2.5 and 2.6
def plan_text(plan: PlantPlan) -> str               # Req 2.2, 2.3
def promise_table(record: PlanterRecord) -> str     # Req 2.8, 15.8
def run_plant(args) -> int
```

Arguments: `--repo`, `--spec`, `--out` (required), `--confirm-credits` and `--controls` (flags), `--per-promise` (read as text, checked 1 to 10, default 3), `--promise` (repeatable, `action="append"`), `--kiro-cli` (`nargs="*"`, so an empty list gets the planter's own message that names `--kiro-cli`, then `drillcmd.check_kiro_cli`). The checks follow Req 2.7: Requirement 1, then the Out_Folder checks, then the credits gate, then containment inside `pipeline.run`. The Out_Folder test uses `os.path.realpath` and `guardscratch.path_within` against the Repo. The confirm-credits pattern is the Guard Drill's: print the plan and the fixed line, start nothing, exit 2.

Exit codes: 0 completed (any mix of states, headcount passed), 1 containment error, removal failure, headcount error, double-red base commit or an unexpected error, 2 any input fault or a missing `--confirm-credits`.

### `launchfail.py`

```python
def launch_failure(exit_code: int | None, stdout: str, stderr: str) -> str | None
```

Same rules as the Guard Drill classifier: a non-zero exit with output that matches an agent-not-found, login or unknown-option pattern, or with no stdout at all, is a launch failure; a zero exit with no model output and an `Error:` line on stderr is one too; a session with model text is not. The quoted line is cut at 300 characters and ends with the exit code. The module imports only `re`.

### The NOT TESTED map state

The change is read from the record and nothing else, so `render` and `drill` stay pure functions of the record.

| File | Change |
|---|---|
| `records.py` | `DrillRecord.not_tested: dict[str, str]`, Promise_Id to `"<reason code>: <reason>"`. `drill_record_to_dict` writes the key only when the mapping is non-empty, so a record without a NOT TESTED promise serialises to the same bytes as before. `drill_record_from_dict` reads `d.get("not_tested", {})` and raises `ValueError` unless it is an object of strings. |
| `drillcmd.py` | `prepare` calls `plantrecord.load_not_tested(args.rabbits, spec.criteria)` after `load_rabbits`. `DrillPlan.not_tested` carries the result and `assemble_record` stores it. A rabbit folder with no `planter-record.json` gives `{}`, so the command behaves as before (Req 15.6). An invalid file is an `InputError`, exit code 2 (Req 15.7). |
| `mapview.py` | In the branch that today builds `CellView("no rabbit", ...)`, a promise that is in `record.not_tested` gets `CellView("NOT TESTED", 0, 0, 0, (), note=<reason>)` in every gate column, and its `RowView.not_tested` is the reason. A promise that has a rabbit takes the old branch, so its entry is ignored (Req 15.2). |
| `maptext.py` | After the lines of a row whose `RowView.not_tested` is non-empty, one line `not tested: <reason>`, indented under the criterion column, cleaned of control characters and cut with `...` so it is at most 100 characters (both the table and the stacked layout). |
| `maphtml.py` | A cell with a `note` is rendered as `<td><details><summary>NOT TESTED</summary><p>reason: ...</p></details></td>`, with the reason passed through `esc`. A cell without a `note` renders as before. |

`promisemap.py`, the gate ratings and the gate lines do not change: a NOT TESTED row has no rabbit, so no tally moves. The label `NOT TESTED` is 10 characters and fits the 12-character gate column.

### Controls

A Control is a diff the drill must catch (loud) or must not block (clean). It cannot sit in the top-level `rabbits.json`, because the manifest has three keys and no marker, and because a Control would move the gate ratings. So a valid Control is written to `controls/` as a second, complete Rabbit_Folder, and each Control also has an entry in the Planter_Record.

The three markers of Req 13.10 are:

1. **The folder.** `controls/` exists only for Controls.
2. **The id.** `ctl-loud-1` and `ctl-clean-1`. `drillcmd.execute` prints one line after the existing `drill complete` line when any rabbit id starts with `ctl-`: `controls run: a loud control should read caught and a clean control should read escaped in every gate column.` When only some ids start with `ctl-` the line says that controls and rabbits are mixed and that the gate lines count both. The map bytes do not change.
3. **The description.** `control loud: <text>` or `control clean: <text>`. It reaches the drill record as the rabbit claim, and the HTML map shows it in the cell detail.

How a person reads the result is in `planter/README.md` (Req 13.10): `python -m redrabbit drill --rabbits <Out_Folder>/controls ...` is a second command; a loud row should read `caught` in every gate column, a clean row `escaped`.

## Data Models

### Folder layout

```
<Out_Folder>/
  p1-AC-1-r1.diff  p1-AC-1-r2.diff  p3-AC-3-r1.diff ...      # Rabbits only, byte-exact
  rabbits.json                                                 # slice format, written last
  planter-record.json                                          # version 1
  witnesses/
    test_w1.py  test_w3.py ...                                 # Valid_Witnesses, named by Promise_Position
    invalid/
      test_w2.py ...                                           # Witness_Files that failed a check
  rejected/
    p1-AC-1-r3.diff  p2-AC-2-r1.diff  ctl-clean-1.diff ...     # refused, Collateral and invalid-Control diffs
  controls/                                                    # only when at least one Control is valid
    ctl-loud-1.diff  ctl-clean-1.diff
    rabbits.json                                               # slice format, controls only
```

`manifest.load_rabbits` globs the top level only, so `witnesses/`, `rejected/` and `controls/` are never read as rabbits by a drill of the Out_Folder.

### `rabbits.json` (unchanged format)

```json
{
  "rabbits": [
    {"diff": "p1-AC-1-r1.diff", "criterion": "AC-1", "description": "change_binary_operator: attempt count off by one when max_attempts is 1"}
  ]
}
```

Exactly the three string keys. `description` is `<bug_shape>: <situation>` cut at 300 characters. Entries are ordered by Promise_Position, then by `k`. A run with no Rabbit writes `{"rabbits": []}`.

### `claims.json` (written by the Planter_Agent)

```json
{
  "claims": [
    {
      "diff": "candidate-1.diff",
      "bug_shape": "change_numeric_literal",
      "situation": "one input class or one edge, on one line, at most 200 characters",
      "quote": "words copied from the criterion text on one line"
    },
    {
      "diff": "candidate-2.diff",
      "bug_shape": "other",
      "shape_reason": "why none of the 15 named shapes fits, on one line",
      "situation": "...",
      "quote": "..."
    }
  ]
}
```

| Field | Type | Rule |
|---|---|---|
| `diff` | string | Matches `candidate-[0-9]{1,3}\.diff`; names a file in the scratch folder; named by one claim only. |
| `bug_shape` | string | One of the 16 Glossary names. |
| `shape_reason` | string | Required and non-empty for `other`; ignored for other shapes. |
| `situation` | string | Non-empty, one line, at most 200 characters. |
| `quote` | string | Single line, at least 3 words (or the whole text when it has fewer), an exact case-sensitive substring of the Promise text. Checked by `check_quote`, not by the parser. |

### Rabbit_Id

`p<position>-<sanitized Promise_Id>-r<k>`, for example `p1-AC-1-r2`. It is unique within a run because it holds the position and the rank, and it matches `RABBIT_ID_RE`. Control ids are `ctl-loud-1` and `ctl-clean-1`.

### `planter-record.json` (version 1)

The record is UTF-8 JSON, no BOM, LF, written through `outfiles.write_text_file`. Key order is fixed by construction, so `dumps(loads(dumps(r))) == dumps(r)`.

| Path | Content |
|---|---|
| `version` | `1` |
| `run.status` | `completed`, `base red`, `headcount failed`, `removal failed`, `containment` or `crashed` |
| `run.spec_folder`, `run.base_commit`, `run.requirements_sha256` | Repo-relative Spec_Folder, 40-hex commit, SHA-256 of the Requirements_File bytes |
| `run.options` | `per_promise`, `promises` (list or `null`), `controls`, `kiro_cli` (list) |
| `run.started_at`, `run.ended_at` | ISO 8601 UTC |
| `run.versions` | `python`, `pytest`, `hypothesis`, `git` |
| `run.rules` | `test_path_rule`, `source_rule`: version text from `rules.rule_text()` |
| `run.isolation_notes` | The fixed text below |
| `run.notes` | Fixed list. It states that the bug shape is the agent's claim and that the planter checks only that the label is one of the 16 names. |
| `strip.witness`, `strip.planter` | `{deleted_count, deleted_first_200, deleted_dirs}` or `null` when no session of that kind started |
| `promises[]` | One entry per Promise of the Requirements_File, in position order (below) |
| `controls` | `null` without `--controls`, else a list of control entries |
| `sessions[]` | `{role, promise_id, agent, launch_args, result, launched, reason, duration_seconds, output_excerpt}`; `launch_args` has the prompt replaced by `sha256:<hex>`; `result` is `ran` or `did not run`; the excerpt is cut at 2,000 characters |
| `cost.sessions_started` | `{witness, planter, control, total}` counted from `launched` |
| `cost.credit_readings` | `{before, after}`, each `{text, figure, reason}` or `null`. `after` is `null` when no session started. |
| `cost.credits_used` | `after.figure - before.figure` or `null` |
| `cost.usage_args` | The arguments used for the reading |
| `headcount` | `{result: passed or failed or not run, planted_count, counted_back_count, message}` |

`isolation_notes` text: "Test paths (rule version 1) are deleted from the disk of each agent worktree before its session. Not covered: the worktree's .git entry links to the Repo, and reads outside the worktree are refused by the Kiro hook, which Kiro treats as no block if the hook cannot start; example code inside docstrings, comments and non-test documents of the source; what the model learned in training; non-test files that quote tests."

`promises[]` entry:

| Field | Content |
|---|---|
| `promise_id`, `position`, `text` | As the parser returned them |
| `state` | `valid rabbits` or `NOT TESTED` |
| `reason_code`, `reason` | `null` and `""` for `valid rabbits`; a code from `REASON_CODES` and the detail for NOT TESTED |
| `witness` | `null` or `{file, sha256, valid, invalid_reason, runs: [RunSummary x3], combined: RunSummary or null}` |
| `rabbits[]` | Rabbit entries (below). Never empty when the state is `valid rabbits`. |
| `rejected[]` | `{rabbit_id, promise_id, stage, reason, collateral: [{promise_id, witness_file, failing_test_ids}], path}`; `stage` is one of `claims`, `cap`, `quote`, `diff check`, `apply`, `own witness`, `isolation`, `did not run`; `path` is `rejected/<id>.diff` or `null` when no diff text exists |

Rabbit entry: `{rabbit_id, promise_id, diff, bug_shape, shape_reason, situation, quote, witness_file, witness_before: {result: "passed", runs: [RunSummary x3]}, witness_after: {result: "failed", exit_code, failing_test_ids}, proof: {applies, own_witness_fails, isolation: {result, others: [{promise_id, witness_file, exit_code, outcome}]}, base_is_green}}`. Each proof check result is `pass` for a Rabbit.

`RunSummary`: `{exit_code, tests_selected, tests_executed, failing_test_ids, outcome, duration_seconds}`; `outcome` is `green`, `red`, `timeout` or `did not run`.

Control entry: `{kind: "control", mode, rabbit_id, promise_id, expected_verdict: "CAUGHT" or "ESCAPED", valid, reason, diff_check, proof, arms, path}`.

### Headcount_Record

| `DrillRecord` field | Value |
|---|---|
| `base_commit`, `spec_file`, `spec_hash` | Base_Commit, Repo-relative Spec_Folder, SHA-256 of the Requirements_File |
| `rabbits` | One `CodeRabbit` per Candidate or Control for which a worktree was created and a patch tried (applied or not): `rabbit_id`, `promise_id`, `patch` (the exact diff text), `patch_id` (`replay._patch_id`), `claim` = the manifest description, `situation`, `status="planted"`. A Candidate refused before a worktree is created is not listed. |
| `planted_count` | `ledger.planted_count`: ids whose patch applied in at least one worktree |
| `plant_errors` | `ledger.plant_errors` |
| `skipped_rabbit_ids` | Ids of listed candidates whose patch did not apply anywhere |
| `worktree_paths` | `ledger.worktree_paths` (every worktree: stripped, validity, combined, proof, control) |
| `answers`, `baseline_answers` | `{}` and `ledger.baseline_answers` (the two arms of a clean control) |
| `commands`, `reviewer_answers_present`, `reviewer_settings` | `ledger.commands`, `False`, `None` |
| `remote_snapshot`, `repo_files_sha256`, `repo_files_excluded` | Taken before the first worktree; `[]` because the Out_Folder is outside the Repo |
| `criteria`, `not_tested` | The spec criteria, `{}` |
| `started_at`, `ended_at`, versions | From the run |

Then `counted_back = len(rabbit ids) - len(skipped)` and the headcount compares it with `planted_count`.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: the criteria that say a rabbit is real (10.3 to 10.7, 11.8, 12.6, 13.8) are one invariant about what may enter `rabbits.json`, so they form Property 1. The criteria on paths in a diff (8.2, 8.5, 8.8, 8.9) collapse into Property 2, and 8.4 and 8.7 into Property 3. The record rules (10.8, 10.9, 12.3 to 12.5, 12.13, 12.14) are one statement about promise states, Property 4. The deletion criteria (5.6, 5.8, 5.9) are Property 5. Criteria that only fix a text or a field (1.1 to 1.5, 4.1, 4.2, 4.6, 12.1, 12.2) are examples and appear in the Testing Strategy, not here.

### Property 1: Every rabbit is fully proven, and nothing else is written as one

*For any* set of candidates with any outcomes (diff check result, quote result, patch result, own-witness result, other-witness results, did-not-run) and any controls, every entry of the written `rabbits.json` names a candidate whose diff check passed, whose quote is a substring of its criterion, whose patch applied, whose own witness exited 1 with a failed test, whose every other witness exited 0 with all selected tests executed, and for which the base commit was green; and no refused candidate, no Collateral candidate, no candidate that did not reach a verdict and no Control appears in `rabbits.json`, in the top level folder, or among its `*.diff` files.

**Validates: Requirements 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.10, 11.5, 11.8, 12.6, 13.8**

### Property 2: The diff check never accepts a path outside the source rule

*For any* diff text, `check_diff` accepts it only when every path read from its `diff --git`, `---`, `+++`, `rename from`, `rename to`, `copy from` and `copy to` lines satisfies `is_source_path`. In particular *for any* diff that names a test path, a spec, anything under `.kiro/`, a configuration, packaging or CI file, a file that is not `.py`, or a path with `..`, an empty component, a drive letter, a backslash or an absolute form, `check_diff` refuses it and the reason names the path. Replacing one path of an accepted diff with a path that fails the source rule makes the diff refused.

**Validates: Requirements 8.2, 8.5, 8.8, 8.9, 8.10**

### Property 3: An accepted diff is narrow and plain

*For any* diff text, `check_diff` accepts it only when the text is UTF-8 that ends with a line feed and starts with `diff --git`, it holds at least one hunk whose counts match its lines, it changes at most 2 files and at most 12 added and removed lines together, and it creates, deletes, renames, copies, changes the mode of, or links no file and holds no binary patch and no quoted path. Any diff that breaks one of these is refused with a reason that names the construct or `not narrow`.

**Validates: Requirements 8.4, 8.6, 8.7**

### Property 4: Every promise appears exactly once with a state and a reason

*For any* Requirements_File with any number of promises, any `--promise` selection and any mix of stage outcomes (session did not run, no file, invalid witness, unjudged candidates, all collateral, valid rabbits), the Planter_Record holds exactly one entry for each Promise_Id in Promise_Position order, and the entry's state is `valid rabbits` with a non-empty rabbit list, or `NOT TESTED` with exactly one reason code from the fixed set. A promise that is not selected is `NOT TESTED` with `not selected`. A promise with a rabbit is never NOT TESTED, and a promise whose every judged candidate was Collateral is `all rabbits collateral`.

**Validates: Requirements 10.8, 10.9, 12.3, 12.4, 12.5, 12.13, 12.14**

### Property 5: A witness writer's worktree holds no test path

*For any* file tree (any depth, any names, with test directories, test file names, `.kiro/red-rabbit/` content, links and read-only files), after the strip the walk of the tree finds no path that `is_test_path` calls a test, every path that `is_test_path` does not call a test and that does not lie under a deleted folder is still present, the report lists each deleted file, and the scratch folder is created after the deletion. The same holds for the Stripped_Worktree of a real repository built from that tree.

**Validates: Requirements 5.6, 5.8, 5.9, 5.10**

### Property 6: The test-path rule is pure, case-blind and slash-blind, and sources are never tests

*For any* path, `is_test_path` gives the same answer for the path with each `\` replaced by `/`, with its letters in any case, and with leading, doubled or trailing separators on the components. *For any* path with a directory component in the Req 5.2 list or under `.kiro/red-rabbit/`, and *for any* file whose stem starts with `test_` or `test-`, ends with `_test` or `-test`, or equals `test`, `tests` or `conftest`, the answer is true. *For any* path, `is_source_path(path)` implies `is_test_path(path)` is false.

**Validates: Requirements 5.1, 5.2, 5.3, 5.4, 8.1, 8.2**

### Property 7: A rabbit's quote is a substring of its criterion

*For any* Promise text and any quote string, `check_quote` accepts the quote only when it is single-line, has at least 3 words (or as many words as the Promise text when that has fewer), and is an exact, case-sensitive substring of the text. *For any* planter run, every rabbit entry of the Planter_Record holds a quote that is a substring of the Promise text of the entry it sits in, word for word as the agent gave it, and a candidate whose quote is not a substring is refused with `quote not found in the criterion`.

**Validates: Requirements 9.11, 9.12, 12.8**

### Property 8: The written manifest loads with the slice loader unchanged

*For any* set of rabbits (any Promise_Ids of the spec, any `bug_shape`, any single-line situation of up to 200 characters), the folder written by `write_out_folder` loads through `manifest.load_rabbits` with no error and with no change to `manifest.py`. Each loaded rabbit has the Rabbit_Id, the Promise_Id and the diff text of its source, each manifest entry has exactly the keys `diff`, `criterion` and `description`, each description is `<bug_shape>: <situation>` cut at 300 characters with no CR and no LF, and the entries are ordered by Promise_Position then by candidate rank.

**Validates: Requirements 11.1, 11.2, 11.6**

### Property 9: A diff is written byte for byte

*For any* diff text that is valid UTF-8, including text with CRLF, lone CR, lone LF, tabs and non-ASCII characters, the file `write_diff` produces holds exactly `text.encode("utf-8")`, with no byte order mark and no newline translation, and `manifest.load_rabbits` reads back the same text.

**Validates: Requirements 11.3, 11.4**

### Property 10: Rabbit_Ids match the pattern and do not collide

*For any* Promise_Position from 1 to 999, any Promise_Id string (including empty, non-ASCII, whitespace and 300 characters long) and any rank `k` from 1 to 999, `rabbit_id` returns `p<position>-<sanitized>-r<k>` that matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` and that holds only the characters `A-Za-z0-9._-`. *For any* two different pairs `(position, k)`, the two ids differ whatever the Promise_Ids are.

**Validates: Requirements 9.8, 11.2, 11.3**

### Property 11: The claim parser is total and fails closed

*For any* byte string, `parse_claims` returns without raising. Every claim it returns has a `diff` that matches `candidate-<n>.diff`, a `bug_shape` that is one of the 16 names, a non-empty single-line `situation` of at most 200 characters, a string `quote`, and, when the shape is `other`, a non-empty single-line `shape_reason`. *For any* input that is not UTF-8, not JSON, not an object with a `claims` list, or whose claim lacks a field or has a field of the wrong type or an unknown shape, that claim (or all of them) is reported as a fault by name and never returned as valid. *For any* number of candidate files above `--per-promise`, exactly the first `--per-promise` by numeric suffix stay candidates and each other is refused with `over the per-promise cap`.

**Validates: Requirements 9.8, 9.9, 9.10**

### Property 12: The headcount counts back

*For any* mix of candidates and controls whose patches apply or fail to apply in any number of worktrees, the Headcount_Record satisfies `len(rabbit ids) - len(skipped_rabbit_ids ∩ rabbit ids) == planted_count`, every id in `skipped_rabbit_ids` is also in `plant_errors`, no candidate refused before a worktree was created is listed, and after a run on real temporary repositories `run_headcount` passes, leaves no worktree and leaves the live list empty.

**Validates: Requirements 3.3, 3.7, 3.8, 3.9**

### Property 13: The Planter_Record round-trips

*For any* valid Planter_Record (any mix of states, rabbits, rejected entries, sessions, controls, readings, headcount figures), `dumps(r)` followed by `loads` gives a record equal to `r` in every field, and `dumps(loads(dumps(r))) == dumps(r)`. *For any* text that is not a record of version 1, `loads` raises `ValueError` that names the first fault.

**Validates: Requirements 12.1, 12.12, 15.7**

### Property 14: The Drill_Record round-trips with `not_tested`

*For any* valid Drill_Record, including any `not_tested` mapping of strings, `drill_record_from_dict(drill_record_to_dict(r))` equals `r` in every field. *For any* record with an empty `not_tested`, the serialised dict has no `not_tested` key, and *for any* dict with no such key the loaded record has `not_tested == {}`.

**Validates: Requirements 15.4, 15.5**

### Property 15: NOT TESTED is additive in the promise map

*For any* Drill_Record and any `not_tested` mapping, every promise that has no rabbit and is in the mapping gets the label `NOT TESTED` with its reason in every gate cell and one reason line in the text map, no text map line is longer than 100 characters, and every promise that has a rabbit is rendered exactly as it is without the mapping. *For any* record, adding `not_tested` entries only for promises that have rabbits leaves the text map and the HTML map byte-identical, and a record with an empty mapping renders the same bytes as a record loaded from a dict with no `not_tested` key.

**Validates: Requirements 15.1, 15.2, 15.3, 15.4**

### Property 16: A launch failure is never read as a model decision

*For any* exit code, stdout and stderr, `launch_failure` returns without raising. A non-zero exit code with empty stdout always gives a failure that quotes a line of at most 300 characters and the exit code. A zero exit code with non-empty stdout never gives a failure. *For any* session whose launch failed, the planter answers DID_NOT_RUN, uses none of the output, and the promise is NOT TESTED with `no witness` (witness stage) or `did not run` (planter stage), never `witness invalid` and never `no rabbit bred`.

**Validates: Requirements 4.3, 4.4**

### Property 17: Credit figures parse, and a reading never stops the run

*For any* used amount and plan total rendered as `Credits (<used> of <total> covered in plan)` with any thousands commas and any ANSI colour around it, `parse_credits` returns the used amount. *For any* text without that shape, including prose, empty text and arbitrary bytes decoded with replacement, it returns `None` and does not raise. *For any* pair of readings, `credits_used` is the difference when both figures exist and the difference is not negative, and `None` otherwise.

**Validates: Requirements 14.2, 14.3, 14.4**

### Property 18: A witness is valid only when it is stable on the base commit

*For any* sequence of witness runs, `judge_validity` returns valid only when there are exactly three runs and each ends with exit code 0, executes at least one test, executes every selected test, and has no skipped, deselected or expected-failure test and no timeout. *For any* byte string, `check_witness_source` returns no fault only when it is UTF-8, at most 65,536 bytes, parses, and holds a top-level `test_` function or `Test` class.

**Validates: Requirements 6.5, 7.1, 7.3, 7.4**

### Property 19: Input checks accept exactly the allowed values

*For any* text, the `--per-promise` check accepts it exactly when it is the decimal form of an integer from 1 to 10. *For any* number of selected promises N and any `--controls` setting, the plan estimate is `2N` sessions plus 2 when controls are set. *For any* `--kiro-cli` value list, the check refuses an empty list and any empty argument and names `--kiro-cli`.

**Validates: Requirements 1.6, 1.8, 2.3**

### Property 20: Prompts carry the promise and never the tests

*For any* Promise (any id, any multi-line text) and spec folder, the witness, planter and control prompts contain the Promise_Id, the verbatim text and the spec folder, end with the closing `AGENT:` instruction, and contain no witness text and no path from the Test_Path_Rule. The planter prompt lists all 16 shape names. *For any* two different promises, the witness prompt of the first does not contain the text of the second.

**Validates: Requirements 4.9, 6.2, 6.3, 9.2, 9.4, 9.7**

## Error Handling

| Situation | What happens |
|---|---|
| Any fault of Requirement 1, an Out_Folder that is non-empty, not a folder, or inside the Repo, or a bad `--kiro-cli` | One message, exit 2. No worktree, no process, nothing written. The first failing check in the order of Req 2.7 is reported. |
| `--confirm-credits` absent | The plan and the fixed line are printed, exit 2. No `kiro-cli`, no pytest, no worktree, no live entry, no Out_Folder. |
| `ContainmentError` at the start | Message from the Engine, exit 1. No session, no pytest, no write. |
| A Kiro session cannot start (`OSError` for a missing executable, `ContainError` on the Turn, `WorktreeError`, `StripError`, failed preflight) | Not counted as a session. Outcome DID_NOT_RUN with the reason. The promise is NOT TESTED (`no witness` or `did not run`). The run goes on with the next promise. |
| A Kiro session launches and fails (login, agent not found, unknown option, hook never fired, no `AGENT:` line, timeout) | Counted as started. DID_NOT_RUN. `launch_failure` supplies the quoted error line (300 characters) and the exit code. No output is used. Timeouts stop the whole process tree and say `timed out after 600s`. |
| The session changed a path outside its scratch folder (`git status` differs) | DID_NOT_RUN naming the path. Its output is not used. |
| The hook refuses a read or write outside its roots | The agent sees a refused tool call. The session continues. Nothing in the planter changes. |
| `witness.py` missing, not UTF-8, over 65,536 bytes, unparsable, or with no test | NOT TESTED, `no witness` for a missing file and `witness invalid` for the others. The reason names the check. The file is kept in `witnesses/invalid/`. |
| A witness is flaky, skips, deselects, times out (300 s) or fails on the base commit | NOT TESTED, `witness invalid` with the first failing test id, exit code or timeout. |
| The combined run of all valid witnesses is red | The failing witnesses are dropped as invalid. The rest run together again. A second red run starts no planter session, marks the remaining promises `witness invalid`, writes the record only, and exits 1. |
| `claims.json` missing or unreadable, a claim with a fault, a candidate with no claim | Each affected candidate is refused with a reason that names the fault. If no candidate is left, `no rabbit bred`. |
| A diff over 65,536 bytes or not UTF-8 | The candidate is refused. No diff text is kept. |
| The diff check refuses | Refused, the diff is kept in `rejected/`, no worktree is created for it. |
| `git apply` fails | Refused with `patch did not apply` and the git message. The candidate stays in the Headcount_Record, in `plant_errors` and `skipped_rabbit_ids`, so the count balances. |
| The own witness does not fail (exit 0, 2 to 5, timeout) | Refused with `bug is not real` and the exit code. |
| Another witness fails | Collateral. The diff goes to `rejected/`, the tripped witnesses are in the record. |
| `ContainError` or a timeout in a proof run | The candidate gets `did not run` for that check. It is not written and is counted as not judged. |
| A worktree removal fails | The live entry stays (the drill's own rule). The pipeline starts no further session. The remaining stages are `did not run`. The final cleanup attempts every other path. The headcount fails, the record is written, nothing else is, exit 1. |
| `HeadcountError` | The record is written with the figures and the message, nothing else is written, each error and the record path are printed, exit 1. |
| A usage reading fails | The reading is `null` with a reason. The run continues. |
| The Out_Folder cannot be created or written | A message, exit 1. Earlier files stay; `rabbits.json` is last, so a folder that lacks it is refused by the drill. |
| An unexpected exception | Worktrees are cleaned up, the record is written with `run.status` `crashed` when possible, the error is printed, exit 1. `KeyboardInterrupt` and `SystemExit` clean up and are re-raised. |

Limits the design accepts, each stated in the README:

- A witness is written without a shell, so the agent cannot run it. Some witnesses will be invalid. The record says which and why.
- The agent writes unified diffs by hand, and hand-written hunk counts are often wrong. Such a candidate is refused with `patch did not apply`. A later change could let the agent write the changed file and have git compute the diff, but that would change Req 9.2 and is not done here.
- The hook that denies reads outside the worktree is fail-closed, but Kiro treats a hook that cannot start at all as no block. The preflight, the heartbeat and the `git status` check cover the cases they can; the residual is named in `isolation_notes`.
- The `/usage` command is taken from third-party reports for older kiro-cli versions. The Driver runs it once by hand before the acceptance run. If it does not give a figure, the reading is `null` and the credits used are unknown.
- Output excerpts in the record can hold local paths. The Driver reads the record before committing it. No redaction is added, because agent output holds no environment values (the agent has no shell).
- Hypothesis cannot test that Kiro itself obeys the hook. That is the Driver's check in the acceptance run: the Planter_Record lists the deleted paths and the sessions' reasons.

## Testing Strategy

### Approach

The suite has two halves that complement each other. Example tests fix behaviour that does not vary with input: wiring, fixed text, layouts, each stand-in mode, each named fault. Hypothesis property tests (Hypothesis 6.150.0, pinned in `requirements-dev.txt`, no other library) cover the 20 properties above. Nothing is implemented from scratch that Hypothesis provides.

- Every property test carries a comment `# Feature: planter, Property <n>: <title>` and `# **Validates: Requirements ...**`.
- A test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`. A pure test, and a test that only touches temporary files, uses `@settings(max_examples=100, deadline=None)`.
- Tests make their own temporary directories (`tempfile.mkdtemp` under the system temp, never OneDrive) so the Hypothesis function-scoped-fixture check is not involved.
- Real temporary git repositories from `_gitutil.make_repo` and `install_containment`. No git call is mocked. Every worktree comes from `WorktreeManager.allocate_path`, outside the Repo and outside OneDrive.
- Every `open` passes `encoding="utf-8"`, every write too, every subprocess is an argument list with `encoding="utf-8", errors="replace"`, no `shell=True`. A source-scan test over `skeleton/redrabbit/planter/` and the new test files enforces it.
- Windows 11 with PowerShell is the primary platform, Linux must pass too. The Stand_In is a Python script run as `[sys.executable, <path with a space>]`. The Kiro hook is the `cmd /d /c` form on Windows and the `sh -c` form elsewhere, and the stand-in runs whichever the hook file holds. A link test skips only when the OS refuses `os.symlink` for lack of privilege.
- No test starts `kiro-cli`. A fixture `no_real_kiro` (in `_plant_world.py`, used through `pytestmark`) removes every `PATH` entry that holds a `kiro-cli` executable and asserts `shutil.which("kiro-cli") is None`. A test that forgot `--kiro-cli <stand-in>` then gets a missing executable and a DID_NOT_RUN, never a login or a credit.

### Test levels

| Level | Tests | Git | Pytest | Examples per property |
|---|---|---|---|---|
| Pure | `rules`, `diffcheck`, `claims`, `prompts`, `states`, `proof.judge_proof`, `witness.judge_*`, `usage.parse_credits`, `launchfail`, `plantrecord`, `controls.judge_*`, `cli` input checks, `plan_text`, `promise_table`, `mapview` | no | no | 100 |
| File system | `strip`, `output` (byte-exact write, folder layout, `manifest.load_rabbits` on a folder), `witnessrun` argument building | no (`load_rabbits` runs `git patch-id` on a temp repo, so those two tests use 10) | no | 100 and 10 |
| Real git | Stripped_Worktree of a generated repo, headcount record, `session`, proofs | yes | some | 10 |
| Stand-in, end to end | `pipeline.run` on a small repo with scripted stand-in sessions | yes | yes | 10 |

Property 1 and Property 4 are tested at two levels: the pure decision and writer functions at 100 examples over generated outcome matrices, and an end-to-end run at 10 examples over scenarios chosen per promise from the stand-in modes. Property 5 is tested on generated file trees at 100 examples and on a real repository built from the tree at 10.

### The stand-in

`_plant_standins.py` holds one script, `PLANT_STANDIN`, that plays `kiro-cli`. It is configured by two environment variables: `RR_PLANT_SCRIPT` (a JSON file that maps `<role>:<promise id>` to a mode and its files) and `RR_STANDIN_LOG` (a JSON lines file). For each launch it:

1. Appends a line with its `argv`, `cwd`, the live entries, the agent config it read, and the time.
2. Reads the agent config in `<cwd>/.kiro/agents/<name>.json` and takes the scratch folder from its single `fs_write` allow rule.
3. Calls the Kiro hook command in `<cwd>/.kiro/hooks/red-rabbit-guard.json` with a `read_file` payload (and, in the `read-outside` mode, with a payload that reads outside the worktree, recording the hook exit code).
4. Writes the mode's files into the scratch folder, prints a line and the closing `AGENT: <name> ok`.

When `argv` holds `/usage` it prints the next entry of a scripted list instead (a report line, prose, or an error). The role comes from `--agent`, the promise id from the first line of the prompt (`Promise id: <id>`), the control mode from the prompt.

| Mode | The stand-in does | Expected outcome | Test |
|---|---|---|---|
| `witness-valid` | writes a stable passing witness | witness valid, three green runs | pipeline example |
| `witness-fails-base` | writes a witness that fails on the clean code | NOT TESTED, `witness invalid` | example (listed) |
| `witness-flaky` | writes a witness that passes once and fails once (counter file in temp, outside the worktree) | NOT TESTED, `witness invalid` | example |
| `witness-skip`, `witness-unparsable`, `witness-empty-file` | skip marker, syntax error, no test function | `witness invalid` with the named check | example, Property 18 |
| `no-file` | writes nothing | NOT TESTED, `no witness` | example |
| `diff-touches-test` | candidate diff changes a test file | refused by the diff check, no worktree for it | example (listed) |
| `diff-touches-kiro`, `diff-touches-config` | changes `.kiro/...` or a config file | refused, path named | example |
| `diff-creates-file` | diff with `new file mode` | refused, `create` named | example |
| `diff-narrow-valid` | a narrow bug that breaks its own witness only | Rabbit | pipeline example |
| `diff-own-witness-passes` | a diff that changes nothing observable | refused, `bug is not real` | example |
| `diff-collateral` | a bug that also breaks another promise's witness | Collateral, in `rejected/`, absent from `rabbits.json` | example (listed) |
| `claim-bad-quote` | quote not in the criterion | refused, `quote not found in the criterion` | example (listed) |
| `claim-unknown-shape`, `claim-other-no-reason` | bad claim fields | that candidate refused, fault named | example, Property 11 |
| `claim-too-many` | more candidates than `--per-promise` | the rest refused, `over the per-promise cap` | example, Property 11 |
| `no-agent-line` | no closing line | DID_NOT_RUN | example |
| `no-hook` | does not call the hook | DID_NOT_RUN, `the Kiro hook never fired` | example |
| `launch-fail` | exit 1, `Error: agent not found` on stderr, no stdout | DID_NOT_RUN quoting the line and the exit code, counted as started | example, Property 16 |
| `timeout` | sleeps (with `Limits(session=3)`) | DID_NOT_RUN `timed out after 3s`, process tree stopped | example |
| `write-outside` | writes `<cwd>/<source file>` directly | DID_NOT_RUN naming the path (`git status` differs) | example |
| `read-outside` | calls the hook with a `read_file` path outside the worktree | hook exit 2, recorded in the log | example |

### Example tests asked for by name

| Required example | Test | What it checks |
|---|---|---|
| A diff that touches a test file is refused | `test_plant_diffcheck.py::test_diff_touching_a_test_file_is_refused` and `test_plant_pipeline.py::test_diff_touches_test_is_refused_and_kept_in_rejected` | `check_diff` refuses and names the path. In the pipeline the diff is in `rejected/`, not in the top level, and no worktree was created for it. |
| A witness that fails on the base makes its promise NOT TESTED | `test_plant_pipeline.py::test_witness_failing_on_base_is_not_tested` | State `NOT TESTED`, code `witness invalid`, reason quotes the failing test id, no planter session ran for that promise. |
| A rabbit that trips another witness is Collateral | `test_plant_pipeline.py::test_candidate_tripping_another_witness_is_collateral` | The record lists the tripped witness and its test ids, the diff is in `rejected/`, `rabbits.json` does not list it, and when it was the only candidate the code is `all rabbits collateral`. |
| A quote that is not in the criterion is invalid | `test_plant_claims.py::test_quote_not_in_criterion_is_refused` and the pipeline example | `check_quote` says `quote not found in the criterion`; the candidate never becomes a Rabbit. |
| The written `rabbits.json` loads with the slice loader unchanged | `test_plant_output.py::test_written_folder_loads_with_manifest_load_rabbits` | After a full stand-in run, `manifest.load_rabbits(out, repo, criteria)` returns every rabbit. A source scan asserts `manifest.py` is not in the change set of the planter files. |
| The witness writer's worktree holds no test file | `test_plant_session.py::test_witness_worktree_holds_no_test_path` | The stand-in logs a walk of its `cwd`; the walk finds no path for which `is_test_path` is true, and the sample B paths under `.kiro/red-rabbit/` are among the deleted. |

Further examples from Requirement 16.5:

| Required example | Test |
|---|---|
| `--v3` right after `chat` in every recorded launch | `test_plant_session.py::test_every_launch_has_v3_after_chat` over the stand-in log |
| Exit 2 and no process, no worktree, no Out_Folder entry without `--confirm-credits` | `test_plant_cli.py::test_missing_confirm_credits_starts_nothing` (stand-in log empty, `git worktree list` unchanged, Out_Folder absent) |
| A failed launch is DID_NOT_RUN with the error quoted | `test_plant_session.py::test_failed_launch_quotes_the_error_line` |
| A diff with CRLF lines is written byte for byte | `test_plant_output.py::test_crlf_diff_is_written_byte_for_byte`, Property 9 |
| Controls absent from the top-level `rabbits.json` | `test_plant_controls.py::test_controls_are_in_their_own_folder_only` |
| The agent configs hold no shell, no `*`, one allow-only `fs_write` rule on the scratch folder | `test_plant_prompts.py::test_agent_configs_are_read_and_scratch_write_only` (loads both configs, runs `permissionrule.evaluate_rules` for a write inside and outside the scratch folder and for `execute_pwsh`) |
| The sample B paths under `.kiro/red-rabbit/` are deleted from a Stripped_Worktree | `test_plant_strip.py::test_sample_b_layout_loses_tests_and_old_witnesses` on a repo that has the six sample B shaped paths |

Further example tests for Engine edits: `AgentRun.launched` for ran, timeout, no heartbeat and a refused preflight; `kirohook.build_command` with and without a read root (existing forms byte-identical, new form has the flag literal); `_guard.kiro_main` with `--read-root` (inside 0, outside 2, relative path with `cwd`, no path 2, no flag unchanged); `procguard.exclusive_run` is the old context manager; `drill.live_worktree is drill._live_worktree`; `records` with and without `not_tested`; golden map files of `test_slice_golden.py` unchanged; `outfiles.write_bytes_file` leaves no temp file; `write_text_file` still refuses CR.

Other example tests: the plan text (Req 2.2, 2.3); the check order of Req 2.7 with two faults; `--promise` repeated and unknown; the Out_Folder inside the Repo through a symbolic link; the promise table; the controls notice of the drill and the folder `controls/` loading with `load_rabbits`; `planter-record.json` next to `rabbits.json` giving NOT TESTED rows in the drill, an invalid file giving exit 2, and no file giving the old behaviour; the README of the planter holds the controls paragraph; a scan that every Hypothesis test that calls git or pytest has `max_examples=10`; the static prompt corpus test (Req 9.6, 16.9) over every criterion under `.kiro/specs/` and every description in `apps/line/acceptance-sample-b/rabbits.json`.

### Acceptance run, kept apart from the suite

The suite and the acceptance run share no code path that starts the real `kiro-cli`.

- **The suite** never names the sample B repository. `test_plant_separation.py` scans every test file for the literal `red-rabbit-sample-b` and for a `plant` call with a `--kiro-cli` value that is not a stand-in, and fails on either. The `no_real_kiro` fixture removes `kiro-cli` from `PATH`.
- **The run** is a manual procedure of the Driver, written in `apps/line/acceptance-planter-sample-b/README.md` before the run and filled in after it: the two commands of Req 17.2 (`plant ... --confirm-credits --controls`, then `drill ... --reviewer-agent .kiro/agents/rr-reviewer.json`), the date, the counts and the credits used. Both output folders go into that acceptance folder. A manual `kiro-cli chat --no-interactive --agent-engine=v2 /usage` is run once first to check the credit reading.
- **The check** is `check_acceptance.py`, a plain script (its name does not match `test_*.py`, so no pytest run collects it). It reads the two output folders and the Requirements_File and prints each finding of Req 17.3 to 17.5: at least 6 rabbits, at least 2 rabbits with ESCAPED from `examples`, at least 1 with ESCAPED from `full`, every quote a substring of its promise text, the `.kiro/red-rabbit/` paths among the deleted ones, and both exit codes. Its logic is a pure function `findings(planter_record, drill_record, requirements_text)` with canned-record tests in `apps/line/tests/test_check_acceptance.py`. Those tests run no `kiro-cli` and open no real output.
- **The sign-off** is `signoff.md`, written by Ridwan after the run: one line per escaped rabbit (`real bug`, `equivalent mutant` or `wrong clause`, a date and a name). The README claims a hole only for a `real bug` line and lists every other escape as `unsigned` or with its result. `check_acceptance.py` reports an escape with no sign-off line as `unsigned`.
- **Tasks.** `tasks.md` marks the acceptance run as a Driver task and the sign-off as a Ridwan task. No sub-agent task starts either.
