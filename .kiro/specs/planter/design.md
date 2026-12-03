# Design Document

## Overview

The planter adds one subcommand, `python -m redrabbit plant`, that makes the rabbits the drill consumes. For each acceptance criterion of a Kiro spec it runs one Witness_Agent session (a held-out pytest file and a promise card), checks that the witness is stable on the base commit and prunes the tests that are not, runs one Planter_Agent session (a few narrow candidates, each an edited copy of source files in its own slot, with claims; git computes the diff, the agent never writes one), and proves every candidate against all witnesses. Only a candidate that passes the slot checks, the diff check, the quote check, the history check and four proofs reaches `rabbits.json`. A promise with no such rabbit is written as NOT TESTED with a reason code. The output folder is a normal Rabbit_Folder, so `python -m redrabbit drill --rabbits <out>` reads it with no change to `manifest.py`.

Almost everything the planter needs exists. The worktree manager, the live list, the hardened gate environment, `run_contained`, `guarded_run`, `run_headcount`, the pytest gates, the manifest loader and the promise map are reused as they are. The planter adds orchestration, five pure checks (test-path rule, source rule, diff check, claim parser, proof judge) and a pure quote check, one module that seeds candidate slots and computes diffs, one history check that reuses the headcount's own walk, one pytest runner for single witness files, two record files and one additive map state. Every witness run, including the validity, combined, proof and control runs, happens in a stripped worktree.

### Decisions on the Open Design Questions

| # | Question | Decision | Reason |
|---|---|---|---|
| Q1 | Witness writer: one session per promise or per spec | **One per promise** (Req 6.1 confirmed) | Isolation (proof check 3) means something only if no witness shares a helper, fixture or global with another. A per-spec session writes all witnesses in one context and can share all of them. It also loses every witness when one session fails or times out, and its prompt must show every promise (Req 6.3 forbids that). The per-spec alternative needs `1 + N` sessions instead of `N + N`. For sample B (N = 5) that is 6 against 10 sessions, and 8 against 12 with `--controls`. The extra `N - 1` sessions are the price of independent witnesses. The first acceptance run records the real credits per session in the Planter_Record, so the cost is measured and not guessed. |
| Q2 | Extra Test_Path_Rule patterns | **Add** the directory names `fixtures`, `testdata`, `test_data`, `snapshots`, `__snapshots__` and the file suffixes `.feature`, `.snap`. **Do not add** `pytest.ini`, `tox.ini`, `.coveragerc` or any packaging file. | The added names hold expected outputs, which are test oracles. Configuration files hold no oracle, and an agent needs `pythonpath` and package hints from them. The rule is versioned (`1`), and the deleted paths are listed in the record, so a false positive is visible. See "The Test_Path_Rule" for the sample B check and a second layout. |
| Q3 | May the Planter_Agent see the Witness | **No** (Req 9.7 confirmed) | An agent that sees the witness can write a bug the witness catches by construction, so proof check 2 would prove nothing. The witness lives in the Scratch_Store (system temp), never in an agent worktree. The planter's Stripped_Worktree is a different, fresh worktree. The hook's read root (Q6) makes the Scratch_Store unreachable by absolute path. The Planter_Agent may see the Promise_Card: it reaches the agent only as `card.json` in the agent's own Scratch_Folder (Req 9.1), and holds the situation list that the Witness_Agent wrote before its witness, never a witness line, a witness path or a test path. |
| Q4 | Controls in `rabbits.json` or record only | **Neither**: a second Rabbit_Folder `controls/` plus entries in the Planter_Record | The manifest accepts exactly three keys, so no marker can go into the top-level manifest, and a Control there would be mixed with the ordinary rabbits (recognized controls are excluded from ratings and tallies). A separate folder is a valid Rabbit_Folder, so `drill --rabbits <out>/controls` needs no change. The drill tells Controls from Rabbits by the id prefix `ctl-` or the case-insensitive description prefix `control `, and prints the controls notice and the excluded ids after the map. The observed cell verdicts stay in the map. See "Controls". |
| Q5 | Map renderer change | One additive optional field `not_tested` on `DrillRecord`, one additive `note` on `CellView`, one additive `not_tested` on `RowView`, one new label `NOT TESTED`. The field is omitted from the JSON when empty. | A record with no `not_tested` entry takes the same code path as before and renders the same bytes. See "The NOT TESTED map state". |
| Q6 | What the Witness_Agent can still reach through the `.git` link | **Keep the link, deny reads outside the worktree.** A new optional `--read-root` check in the Kiro hook guard refuses any `read_file` whose real path is outside the agent worktree. | The link cannot be cut: `guarded_run`, `kirohook.exclude`, the preflight and the status check all need git inside the worktree. Permission rules cannot express "everything outside the worktree" (deny beats allow, and there is no negation), and the effect of an `fs_read` deny on a trusted tool is not captured. The hook already guards writes by real path and already fires for `read_file` (captured fact K2), so the same check on reads is enforceable and testable offline. The read check is stricter than the write check, because the probe of kiro-cli 3.5.0 (22 Nov 2026) showed that a `read_file` of a `~` path outside the worktree succeeded. The hook (`--read-root`) answers exit 2 unless the payload's `path` is a non-empty string with no leading or trailing whitespace, its first component does not start with `~`, it holds no `$` and no `%`, it is joined (when relative) only to an absolute `cwd`, its real path is inside the read root, and it exists (Req 4.12). What stays reachable is listed in `isolation_notes`. |
| Q7 | Where new code lives | **New package `skeleton/redrabbit/planter/`** and one new top-level module `skeleton/redrabbit/launchfail.py`. Twelve Engine files get additive edits (see "Engine edits"), and a new module `candidates.py` and `history.py` keep the slot and history logic out of the Engine. | New modules keep the review surface small. `launchfail.py` is a neutral Engine module so `apps/guarddrill` can import it later (the skeleton cannot import from `apps/`). The planter plans no change to a file under `apps/*/power/` and none to an MCP server module: the parallel `wiring` spec owns them. |
| Q8 | Credit_Reading and session count | `/usage` is run as `[prefix, "chat", "--no-interactive", "--trust-workspace", "/usage"]` through `run_contained` in an empty temp folder, with a live entry and the Turn. The reading holds a `figures` mapping of named figures: each `<name>: <used>/<total> credits used` line, plus the `Credits (` line under the name `plan`. The credits used are the sum of the per-name differences. A launch is counted through a new `AgentRun.launched` flag. | The driver scripts already run exactly this command (`kiro-step.sh:11`, `stage2.sh:23`). In the driver's usage files (`p1/usage-before.txt`, `p1/usage-after.txt`) the `plan` line `Credits (32.50 of 50 covered in plan)` stayed the same while `kiroween2026: 0.00/4000 credits used` moved to 0.49, so a parser that reads only the `plan` line would record 0.0 credits for every run. `guarded_run` returns no flag that says "the process started", so one additive field is cleaner than matching reason strings. |
| Q9 | Pytest runner for one witness file | New module `planter/witnessrun.py`. The worktree is stripped first (Req 5.13). The file then sits in `<worktree>/.rr-witness/` next to a planter-owned `pytest.ini` (`xfail_strict = true` and nothing else) and a planter-owned `conftest.py` (a Hypothesis profile). pytest runs with `-c`, `--rootdir` and `--confcutdir` pinned to that folder. | The project's own `conftest.py`, `pytest.ini` and plugins do not apply to a witness. `gate.py` is edited by the lane-5 import check (its `_import_roots` now appends each project's source roots), but the names the runner reuses still exist. The runner reuses `build_gate_env`, `pin_cwd`, `run_contained`, `gate._import_roots` and `SeededPytestGate._read_junit`. |
| Q10 | Claim file and Headcount_Record | `claims.json` is `{"claims": [ ... ]}`. Candidates are the changed Candidate_Slots `candidate-<k>/` of the Scratch_Folder, joined to claims by the `candidate` field. The planter computes each diff from the slot (Req 9.17). The Headcount_Record fields are in "Data Models". | A candidate exists even when `claims.json` is unreadable (Req 9.9), so the slots, not the claims, define the candidate set, and `k` is its rank. The agent never writes a diff, so a wrong hunk count cannot refuse a bug that is otherwise sound: `worktree.apply` runs plain `git apply` with no `--recount` (`worktree.py:143-158`), and the sample B source holds column-aligned trailing comments (`retry/_core.py:23-34`) that a hand-written context line must match byte for byte. |

### Research summary

| Finding | Source | Consequence |
|---|---|---|
| `guarded_run` raises `OSError` when the executable is missing, and returns an `AgentRun` with `exit_code`, `stdout` and `stderr` for every launched session. A failed launch (not logged in, agent not found) shows up as "the Kiro hook never fired", because the agent never reached a tool call. | `agents.py` | The planter catches the `OSError` and classifies a returned run with `launch_failure` to quote the error line (Req 4.3). `AgentRun` has no "launched" flag, so one is added. |
| The Guard Drill live command already has a launch-failure classifier and the confirm-credits pattern. It lives in `apps/guarddrill`. | `apps/guarddrill/guarddrill/live.py` | The classifier is copied into `skeleton/redrabbit/launchfail.py` with the same behaviour. `apps/guarddrill` is not edited here (out of scope, its tests pin `live.launch_failure`). A follow-up task turns the Guard Drill function into a re-export. This is the one known duplication. |
| `_live_worktree` in `drill.py` is the only code that registers a worktree on the live list before the patch and unregisters it after confirmed removal. It is private. | `drill.py` | A public alias `live_worktree` is added. The planter creates no worktree any other way. |
| `procguard._exclusive_run` holds the machine-wide Turn and is private. On Linux it locks nothing. The Windows mutex is owned by the thread, so a nested contained run in the same thread does not deadlock. | `procguard.py` | A public alias `exclusive_run` is added and exported. |
| `_guard.kiro_main` checks the real path of `fs_write` and `str_replace` against `--write-root` (the write-root branch, `_guard.py:280-296`). It lets `read_file` through to any path. While an entry is live, `ALLOWED_TOOLS` and `WRITE_TOOLS` are at `_guard.py:210-211` and any other tool is refused at `_guard.py:277-279` (the `state == "empty"` return 0 is at 275-276). | `_guard.py` | An optional `--read-root` check for `read_file` is added, with the stricter rules of Q6. Other read-style tools are already refused. |
| `manifest.load_rabbits` globs only the top level for `*.diff`, so `rejected/`, `controls/` and `witnesses/` are never read as rabbits. It raises when the folder has no diff, so `{"rabbits": []}` makes the drill refuse (Req 11.7). | `manifest.py` | Layout is safe. The empty case needs the printed notice only. |
| `outfiles.write_text_file` refuses a carriage return and encodes text. A diff of a CRLF file holds carriage returns. | `outfiles.py` | An atomic bytes writer is added to `outfiles.py`, and `write_text_file` calls it, so there is one atomic writer. |
| `EXCLUDE_PATTERNS` hides only `.kiro/agents/red-rabbit-*.json` and `.kiro/hooks/red-rabbit-guard.json` from `git status`. | `containment.py` | The two agents are named `red-rabbit-witness` and `red-rabbit-planter`. `agents.PLANTER(path)` already has the name `red-rabbit-planter` and the allow-only write rule, so the planter reuses it with a replaced prompt. |
| `run_headcount` expects `planted_count == len(code rabbits) - len(skipped ∩ code rabbits)`. A candidate whose patch did not apply stays in `rabbits`, goes in `plant_errors` and in `skipped_rabbit_ids`. The drill does this differently: `drillcmd.skipped_ids` (`drillcmd.py:127-136`) keeps plant errors out of `skipped_rabbit_ids`, so the drill's own headcount fails on them. | `headcount.py`, `drill.py`, `drillcmd.py` | The planter departs from the drill on purpose and follows the headcount's rule. `headcountrec.py` builds `skipped_rabbit_ids` itself and never calls `drillcmd.skipped_ids`. The rules in "Data Models" follow the headcount. |
| `headcount._leaked_refs` (`headcount.py:246-283`) reverse-checks every CodeRabbit patch against every commit reachable from the start points and every `AUTO_MERGE` tree, and `run_headcount` (`headcount.py:317-347`) raises on any hit, which discards every proven rabbit of the run (Req 3.10). A no-op hunk and an inverted hunk both trip it (reproduced in scratch). | `headcount.py` | A pure refusal of `no change` and `no-op hunk` in the Diff_Check (Req 8.11) and a `history` stage that runs the same walk before any worktree exists (Req 8.12, `planter/history.py`). `headcount.py` is not edited. A test pins `_start_points`, `_tree_points`, `_reachable` and `_matching_rabbits`. |
| `worktree.apply` runs plain `git apply` with no `--recount` (`worktree.py:143-158`). The sample B source holds column-aligned trailing comments (`retry/_core.py:23-34`) that a hand-written context line must match byte for byte. A computed diff from `git diff --no-index` over base and edited copies gave headers `diff --git a/retry/_core.py b/retry/_core.py`, passed `git apply --check` and got a patch id (checked in scratch). | `worktree.py`, review | The agent edits slot copies and git computes the diff (Req 9.15 to 9.17, `planter/candidates.py`). Hand-written diffs are not asked for. |
| Promise ids are the bracket label (`AC-1`) or the number (`parser._CRITERION_RE`, `parser.py:11`), and the Promise text is every line of the criterion, verbatim (`parser.py:23` and `:77`). It therefore opens with the list number, the marker and the title (`1. **[AC-1] Success path** —`) and wraps names in backticks. | `parser.py` | A Clause_Quote is checked against the Criterion_Body (the text after the marker, the title and one separator), with backticks and asterisks ignored on both sides, and the stored quote is the exact span of the Promise text (Req 9.11, 9.18). A test pins `parser._CRITERION_RE`. |
| `gate._import_roots` walks the worktree for project folders, appends each one's source roots, keeps a project folder under a test path (skipping only its declared name), and falls back to the worktree root when there are none (`gate.py:62-86`). Sample B tracks `tests/__init__.py`, and its spec names both test modules. `SeededPytestGate._read_junit` (`gate.py:319-336`) drops skipped cases. | `gate.py` | A witness run in an unstripped tree could import the project's tests or helpers and pass on them, which breaks the held-out rule. Every witness run is stripped (Req 5.13, Q9). The runner reads `<skipped>` elements from the junit file itself (Req 7.12). |
| Kiro_Session probe: `kiro-cli` 3.5.0, 22 Nov 2026, `chat --v3 --no-interactive --agent red-rabbit-witness --trust-tools=read_file`, through `agents.guarded_run` with a second logging hook. Fact (a): the one `fs_write` allow rule on `.red-rabbit-scratch/**` auto-approved the write (`.red-rabbit-scratch/a.txt` was created with only `read_file` trusted). | driver probe | Change nothing in `launch_args`. |
| Fact (b), same probe: the write tools are exactly `fs_write` (payload keys `path`, `text`) and `str_replace` (keys `path`, `oldStr`, `newStr`, `replace_all`). | driver probe | Change nothing in `ALLOWED_TOOLS` or `WRITE_TOOLS`, and nothing in the stand-in. |
| Fact (c), same probe: `str_replace` turned `first` into `second` in `a.txt`, so replace edits are approved. | driver probe | Prompts may ask for replace edits. |
| Fact (d), same probe: the `read_file` payload has a string `path`, plus `offset` and `limit` (null). Relative and absolute paths arrive as given. | driver probe | `--read-root` checks the `path` field. |
| Fact (e), same probe: a `read_file` of `~/rr-probe-marker.txt`, a file in the home folder outside the worktree, succeeded and returned its content. The guard of that time did not stop a `~` read. | driver probe | The read check of Q6 closes this gap. The fact goes into `isolation_notes` (Req 5.10). |
| Fact (f), same probe: Kiro wrote no workspace path itself. `git status --porcelain --untracked-files=all` before held `?? .kiro/hooks/probe-log.json` (the probe's own hook), and after held that plus `?? .red-rabbit-scratch/a.txt`. | driver probe | Change nothing: no path joins the Req 4.8 ignore set (the scratch folder, the agent config and `kirohook.HOOK_FILE`). |
| Denial evidence, same probe: when the guard refused `fs_write` of `outside.txt` (outside the write root), the file stayed absent, stderr held `[tool] status: Failed: Write File`, and `kiro-cli` exited 0. | driver probe | A platform refusal is never a model decision: step 9 of `session.py` answers DID_NOT_RUN (Req 4.11). |
| Defect noted, same probe: the model quoted the hook's refusal as "write outside <garbled character>\.red-rabbit-scratch". The garbled character is an encoding defect in the guard's refusal text on Windows. | driver probe | Out of scope. Noted only. No planter check depends on the refusal text, which is matched by the `red-rabbit:` prefix and by the `status: Failed` line. |
| No `kiro` process was alive after the exit of the probe session. | driver probe | The contained launch (`contained=True`, the default of `agents.guarded_run`) is applied to the sessions of the planter, which still pass it explicitly (Req 4.13, 4.14). The reviewer and the user reviewer already run contained. A survivor is recorded as an escape. |
| The driver's usage files show `Credits (32.50 of 50 covered in plan)` unchanged across a run while `kiroween2026: 0.00/4000 credits used` moved to 0.49, and a later file shows 1128.35/4000. The proven command in the driver scripts is `kiro-cli chat --no-interactive --trust-workspace /usage`. | `red-rabbit-driver/p1/usage-before.txt`, `usage-after.txt`, `p7/spec/usage-after.txt`, `kiro-step.sh:11`, `stage2.sh:23` | The usage command is one constant in `usage.py` and the parser returns named figures (Q8). Any failure to read becomes a `null` reading with a reason (Req 14.3). The Driver runs the command once by hand before the canary and keeps its full output. |

### Size of a run

For N selected promises and a cap of C candidates per promise, a run starts `2N` sessions (`2N + 2` with `--controls`) and two usage reads. Fresh worktrees: `2N` stripped, up to `6N` witness validity (three runs, and three more after a prune), 1 or 2 combined, at most `N·C` proof, plus about 6 for controls. Every one of them is stripped before a witness file is written. Pytest runs: at most `6N + 2` for validity and combined runs, at most `N·C·N` for proof (the own witness runs first and a candidate that does not fail it stops there). Each changed slot costs one `git diff --no-index` run. Sample B at its defaults (N = 5, C = 3): 10 sessions (12 with controls), at most about 65 worktrees, at most 107 witness runs. Sessions dominate the time. Everything runs one at a time because of the Turn.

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
    U1 --> W["Stage W: per promise, witness session in a Stripped_Worktree, structural check, card check, 3 validity runs, prune and 3 fresh runs when tests fail"]
    W --> C{"valid witnesses?"}
    C -->|"none"| OUT
    C -->|"some"| CB["Stage C: all valid witnesses together on the base commit"]
    CB -->|"red twice"| RED["no planter session, record only, exit 1"]
    CB -->|"green"| P["Stage P: per promise, planter session, slot checks, computed diffs, claims, quote check, diff check, history check, proof"]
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
    S->>S: strip test paths, delete repo .kiro/hooks entries, walk and verify, create scratch folder
    S->>S: planter and control only: copy card.json, seed candidate slots from the Scratch_Store copies
    S->>S: git status before
    S->>T: hold the Turn
    T->>G: guarded_run(read_root=worktree, contained=True, timeout=600)
    G->>K: launch_args: chat --v3 --no-interactive --agent ... (through run_contained)
    K-->>G: tool calls pass the Kiro hook, AGENT: line
    G-->>S: AgentRun (launched flag, exit code, output)
    S->>S: release the Turn, git status after, read scratch files and slots, check for a platform refusal and for escaped processes
    S->>D: leave the context, worktree removed, live entry unregistered
```

### Per candidate

```mermaid
flowchart TD
    A["slot candidate-k + claim"] --> SL{"slot checks: seeded path, under the cap, claim present, changed?"}
    SL -->|"no"| R["refused, slot files kept in rejected/"]
    SL -->|"yes"| GD{"git computes the diff from base and edited copy"}
    GD -->|"no change or git error"| R
    GD -->|"diff text"| B{"claim fields valid?"}
    B -->|"no"| R
    B -->|"yes"| Q{"quote matches a line of the criterion body?"}
    Q -->|"no"| R
    Q -->|"yes"| DC{"Diff_Check accepts?"}
    DC -->|"no"| R
    DC -->|"yes"| HI{"history check: diff already in a reachable commit or AUTO_MERGE tree?"}
    HI -->|"yes"| R
    HI -->|"no"| DU{"patch id equal to an earlier rabbit of this promise?"}
    DU -->|"yes"| R
    DU -->|"no"| AP{"Proof 1: git apply in a live worktree, then strip"}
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
    claims.py              #   BUG_SHAPES, claim parser, quote check and criterion body, Rabbit_Id (pure)
    candidates.py          #   source copies, slot seeding and reading, slot refusals, line-ending normalisation, git-computed diffs
    history.py             #   history check: reuses the headcount's own walk, cached for the run
    prompts.py             #   prompt builders and the static planter prompt (pure)
    agentspecs.py          #   AgentSpec values for witness and planter, SCRATCH_DIR
    strip.py               #   strip_tree, find_test_paths, delete_repo_hooks (file system only, no git)
    plan.py                #   PlantPlan, Limits, PlantOutcome (plain dataclasses, no logic)
    session.py             #   Stripped_Worktree + seeding + Turn + contained guarded_run + status guard
    witnessrun.py          #   run one witness file or several, parse junit
    witness.py             #   structural check, card check, validity judge, pruning (pure parts and fresh-worktree runs)
    proof.py               #   judge_proof (pure), run_proof (worktree and pytest)
    controls.py            #   loud and clean control checks
    usage.py               #   Credit_Reading: command, parser, reading
    states.py              #   promise_state (pure)
    plantrecord.py         #   Planter_Record dataclasses, codec, load_not_tested
    headcountrec.py        #   build the Headcount_Record DrillRecord
    output.py              #   write the Out_Folder in order, byte-exact diffs
    pipeline.py            #   stages W, C, P, K, finalisation
    cli.py                 #   argparse, plan text, promise table, run_plant
    README.md              #   what plant does, controls usage, isolation limits, and that the witness and planter prompts were tuned on sample B (Req 6.10)
skeleton/tests/
  _plant_standins.py  _plant_world.py
  test_plant_rules.py  test_plant_diffcheck.py  test_plant_claims.py  test_plant_strip.py
  test_plant_prompts.py  test_plant_session.py  test_plant_witness.py  test_plant_proof.py
  test_plant_candidates.py  test_plant_history.py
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
| `procguard.py` | Rename `_exclusive_run` to `exclusive_run`, keep the old name as an alias, add it to `__all__`. Add `escapes_pending()`, a read-only peek at the escape entries that are pending now (it does not drain the list). | Req 3.5: the Turn must be held around `guarded_run`, which does not take it today. Req 4.14: a surviving process of a contained session is read as an escape, and the pipeline sets its stop reason from it. |
| `agents.py` | `AgentRun.launched: bool = False`, set to true on every return after the agent process started. `guarded_run(..., read_root: Path \| None = None, contained: bool = True)`: `read_root` is passed to `kirohook.write`. `contained: bool = True`: the agent process runs through `procguard.run_contained`; `contained=False` keeps the uncontained launch for callers that ask for it. The planter still passes `contained=True` explicitly. A `ContainError` is returned as DID_NOT_RUN with the error text. | Req 4.10 (session count), Req 4.13 and 4.14, and Q6. The probe saw no `kiro` process after the exit of a session, so the contained launch applies to the sessions of the planter (witness, planter and control roles); the reviewer and the user reviewer already run contained. |
| `kirohook.py` | `build_command` and `write` take `read_root=None`. The flag pairs are built so each flag is literal by construction, and `--read-root <path>` follows `--write-root`. | Q6. Output for existing callers is byte-identical. |
| `_guard.py` | `_kiro_args` accepts `--read-root`. In the live branch (after the non-allowed-tool refusal at `_guard.py:277-279`), when the tool is `read_file` and a read root is given, the payload's `path` must satisfy all of: a non-empty string with no leading or trailing whitespace; a first component that does not start with `~`; no `$` and no `%`; when relative, joined only to an absolute `cwd`; its real path inside the read root (`_inside`); it exists. Otherwise exit 2. A payload with no string `path` is refused. With no `--read-root` nothing changes. | Q6. Reuses `_inside`. The write-root branch (`_guard.py:280-296`) is not touched. |
| `records.py` | `DrillRecord.not_tested: dict[str, str]` (default empty). `drill_record_to_dict` writes it only when non-empty. `drill_record_from_dict` reads it with default `{}` and requires string keys and values. | Q5, Req 15.4 and 15.5. |
| `drillcmd.py` | `prepare` reads `planter-record.json` from the rabbit folder when present, checks its `requirements_sha256` against the Requirements_File bytes it read (a mismatch is an `InputError`, exit 2, naming both hashes and the file) and compares its `base_commit` with the drill's (a difference prints a notice naming both commits and continues). `DrillPlan` gets `not_tested` and `notices` (default empty), `assemble_record` passes `not_tested` on, and `execute` prints one notice line when any rabbit id starts with `ctl-`. | Req 15.6, 15.7, 15.9, 15.10, 13.10. |
| `mapview.py`, `maptext.py`, `maphtml.py` | `CellView.note` and `RowView.not_tested` (both default `""`), the `NOT TESTED` cell, one extra text line, one extra `<p>` in the details element. | Q5, Req 15.1 to 15.3. |
| `outfiles.py` | Add `write_bytes_file(path, data)` (same temp file and `os.replace` pattern). `write_text_file` keeps its CR check and then calls it. | Req 11.3: byte-exact diff writes, with one atomic writer. |

`manifest.py`, `parser.py`, `worktree.py`, `headcount.py`, `containment.py`, `live.py`, `gateenv.py`, `gateapi.py`, `reviewer.py`, `userreviewer.py` and `promisemap.py` are not edited. `gate.py` is edited by the lane-5 import check only in `_import_roots` (and gains the new `importcheck.py` / `_importcheck_plugin.py` modules), none of which the planter relies on beyond the unchanged `_import_roots` and `_read_junit` names. The planter imports these private names, and a test pins that each of them exists, so a rename fails loudly: `gate._import_roots`, `SeededPytestGate._read_junit`, `worktree._remove_tree`, `drillcmd._print_console`, `agents._closing`, `parser._CRITERION_RE`, `headcount._start_points`, `headcount._tree_points`, `headcount._reachable`, `headcount._matching_rabbits` and `replay._patch_id`. `headcountrec.py` does not call `drillcmd.skipped_ids`.

**Engine dependency on the planter through `is_test_path`.** `importcheck.py` (an engine module) imports `is_test_path` from `redrabbit.planter.rules` to skip test paths when it builds the held module-path set. This makes the engine reach into the planter, which the isolation rule did not anticipate. Moving `is_test_path` to an engine-owned module is a larger, riskier refactor, so the dependency is recorded here as an accepted, documented coupling, for the reviewer to sign off.

**Lane-5 import check invariants** (recorded for the reviewer to sign off; there is no stale sentence to rewrite). The `gate.py:62-86` (`_import_roots`) and `gate.py:319-336` (`_read_junit`) citations above stay accurate after fix round 3, which is confined to `importcheck.py` and `_importcheck_plugin.py`.

- `importcheck.source_roots` also returns, as source roots, the parent folder of each package a build config names directly: a dotted `package-dir` key (`package-dir = {pkg = 'lib/pkg'}` gives `lib`), a hatch `packages` path (`packages = ['lib/pkg']` gives `lib`), a poetry `packages` `include` under its `from` (`include = 'pkg', from = 'python'` gives `python`), or a dotted `setup.cfg` `package_dir` value. A package declared at a spot the earlier folder rules do not read is therefore importable by name and held by the import check, through the roots and not through a guessed bare file-name tail.
- `importcheck.held_module_paths` takes the import `roots` (not the whole worktree) and records each file's module path relative to the root it sits under. A bare tail is never recorded from an intermediate non-root folder, so a file named after an installed dependency (`lib/pluggy/__init__.py`, `tools/packaging.py`) is not mistaken for a project module.
- `_importcheck_plugin._source_location` takes the module `name`; a non-source path component counts as a copy only when it sits above the module's own path, never when it is the module's own name.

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

Known false positive, accepted: a production package called `testing`, `test` or `fixtures` is deleted from the agent's view, and, because every witness run happens in a stripped worktree (Req 5.13), from the validity, combined, proof and control witness runs too. The agent then reads less source, and a witness that imports such a package fails its validity runs and is shown as `witness invalid`. The clean Control's `examples` and `full` arms run on the patched worktree without the deletion. The deleted paths are in the record under the kinds `witness`, `planter`, `validity` and `proof`.

`is_source_path(path)` is true only when all of these hold: it ends in `.py`, it is relative with no leading `/`, no `\`, no `:` and no NUL or control character, it has no `..` component and no empty component, `is_test_path(path)` is false, no component is `.kiro`, `.github`, `.git`, `.vscode`, `docs`, `doc`, `build`, `dist`, `site-packages`, `.rr-witness` or `.red-rabbit-scratch` (the last two are added), and the file name is none of `setup.py`, `conftest.py`, `noxfile.py`, `tox.py` or `fabfile.py`. Every comparison of a suffix, a component or a file name with a listed value is made after `str.casefold()` (so `DOCS/conf.py`, `Setup.py`, `.GitHub/x.py` and `.KIRO/x.py` are refused). Source implies not-test by construction.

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

1. The text is not empty (an empty text is refused with `no change`), ends with `\n`, starts with `diff --git `, and `str.encode("utf-8")` does not fail (lone surrogates are refused).
2. Each `diff --git a/<p> b/<p>` header must split into exactly two tokens and `<p>` must be the same in both. A quoted token, a path with a space, a non-ASCII character or a control character (including a `\r` at the end of a header line) is refused with `quoted or unusual path`.
3. Header lines: `index <h>..<h> [<mode>]`, `--- a/<p>`, `+++ b/<p>`. Any of `new file mode`, `deleted file mode`, `old mode`, `new mode`, `rename from|to`, `copy from|to`, `similarity index`, `dissimilarity index`, `Binary files`, `GIT binary patch`, a `/dev/null` path, or an index mode of `120000` or `160000` is refused with a reason that names the construct (create, delete, rename, copy, mode change, binary, symbolic link, submodule).
4. Every path read from `diff --git`, `---` and `+++` must satisfy `is_source_path`. The refusal names the path and, when `is_test_path` is true, says "test file". A path that is a spec, `.kiro/`, a config, a packaging file or a CI file fails `is_source_path` and is refused the same way (Req 8.8).
5. Each hunk is read by its counts (`@@ -a,b +c,d @@`). The lines consumed must match `b` and `d` exactly (a `\ No newline at end of file` line is not counted). A mismatch is refused with `malformed hunk`. At least one hunk must exist.
6. A hunk whose post-image equals its pre-image (the context and removed lines, read in order, equal the context and added lines, read in order; a hunk with no added or removed line is the plain case) is refused with `no-op hunk`. A requirement that a diff "changes at least one line" means that the post-image of some hunk differs from its pre-image (Req 8.11). A git-computed diff of equal files is never passed here: exit code 0 of the computation is `no change` before this check.
7. More than 2 files, or more than 12 added plus removed lines, is refused with `not narrow`.

The refusal for the first fault is the only one reported. `check_diff` never accepts a diff in which any path read from the header kinds fails `is_source_path`. The computed diffs of `candidates.py` pass through this check unchanged, so a test over hand-made texts (a wrong hunk count, a no-op hunk, an inverted hunk, a created file) stays the way to exercise the refusals.

### `claims.py`

```python
BUG_SHAPES: tuple[str, ...]                      # the 16 names of the Glossary, in Glossary order
SLOT_NAME_RE = r"candidate-[0-9]{1,3}"

@dataclass(frozen=True)
class Claim:      # a parsed claim of a planter session
    candidate: str; bug_shape: str; shape_reason: str | None; situation: str; quote: str

@dataclass(frozen=True)
class QuoteResult:
    ok: bool
    reason: str                  # "" when ok
    span: str                    # the exact span of the Promise text; "" when not ok

def rabbit_id(position: int, promise_id: str, k: int) -> str
def sanitize_promise_id(promise_id: str) -> str
def parse_claims(data: bytes | None, mode: Literal["planter", "control"] = "planter"
                 ) -> tuple[list[Claim], dict[str, str], str | None]
    # (valid claims in file order, {slot name: fault} for broken claims, whole-file fault)
def criterion_body(promise_text: str) -> tuple[str, int]        # (body, offset of the body in promise_text)
def check_quote(quote: str, promise_text: str) -> QuoteResult   # pure
```

`parse_claims` is pure and never raises. It requires UTF-8, JSON, an object with a list under `claims`, and for each element an object with the string fields `candidate`, `bug_shape`, `situation`, `quote`, and `shape_reason` when `bug_shape` is `other`. In mode `control` only `candidate` and `situation` are required (Req 13.4), and the other fields are ignored. `candidate` must match `SLOT_NAME_RE`. `bug_shape` must be one of `BUG_SHAPES`. `situation` and `shape_reason` must be non-empty, single-line (`len(s.splitlines()) == 1`, no `\r`, no `\n`) and `situation` at most 200 characters. Unknown keys are ignored. A second claim for an already claimed slot is a fault of that claim. A broken claim is reported by its `candidate` name (or by its list position when `candidate` is unusable) and never stops the parse of the others.

`rabbit_id(position, promise_id, k)` returns `p<position>-<sanitized>-r<k>`, where `k` is the number of the Candidate_Slot. The sanitized id replaces each character outside `A-Za-z0-9._-` with `-` and is cut to 80 characters. The result always matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` because it starts with `p` and is at most 6 + 80 + 4 characters long for `position < 10^3` and `k < 10^3`; the function raises `ValueError` outside those bounds, and the pipeline caps both before calling it.

`criterion_body(promise_text)` takes the text after the match of `parser._CRITERION_RE` (the list number and the id marker). When the match consumed `**`, everything through the next `**` (the title) is dropped as well. Then the leading spaces and one separator (`-`, an en dash, an em dash or `:`) with the spaces after it are dropped. The remaining lines of the Promise text stay whole. The offset lets the check map a match back to the Promise text.

`check_quote(quote, promise_text)` accepts a quote only when it holds no `\r` or `\n`, and, after every backtick and every asterisk is deleted from the quote and from the body and each run of whitespace is collapsed to one space, the quote holds at least `min(3, number of words of the body)` words and is a substring, compared exactly and case-sensitively, of one normalised line of the body. The normalisation keeps an index map from each kept character to its position in the Promise text. The stored span is the original text from the first to the last matched character, widened over any adjacent backticks and asterisks, so it is always a substring of `promise_text` (Req 9.18). A quote that overlaps the marker or the title is not in the body and fails. The refusal reason is `quote not found in the criterion` for a missing substring and a different message for the other faults (a line break, too few words, an empty quote). The record stores the span as `quote` and the agent's own text as `quote_given`.

### `candidates.py`

```python
SEED_LIMIT_BYTES = 4 * 1024 * 1024           # 4 MB, the total of all source copies
MAX_SLOT_FILE_BYTES = 1_048_576               # one slot file larger than this is refused
MAX_SLOT_FILES_READ = 200                     # per slot; further files are ignored and noted

@dataclass(frozen=True)
class SourceCopies:
    folder: Path                              # inside the Scratch_Store, one byte copy per Source_Rule file
    paths: tuple[str, ...]                    # sorted repository-relative POSIX paths
    total_bytes: int
    seeded: bool                              # False when total_bytes > SEED_LIMIT_BYTES

@dataclass(frozen=True)
class SlotFault:
    stage: str                                # "slot"
    reason: str                               # "creates a file: <path>" (+ " (test file)"), "over the per-promise cap", ...
    files: Mapping[str, bytes]                # the refused slot files, repo path to bytes

@dataclass(frozen=True)
class Candidate:
    k: int; rabbit_id: str; slot: str         # slot name "candidate-<k>"
    claim: Claim | None
    diff_text: str | None                     # the computed diff; None until computed or when refused
    stage: str | None; fault: str | None      # first refusal, "" / None while still a live candidate
    refused_files: Mapping[str, bytes]

def collect_sources(root: Path, store: Path) -> SourceCopies
def seed_slots(scratch: Path, copies: SourceCopies, count: int) -> None
def read_slots(scratch: Path) -> dict[str, dict[str, bytes | str]]        # slot name -> {repo path: bytes, or a fault text}
def normalise_edit(base: bytes, edited: bytes) -> bytes                    # pure
def build_candidates(position, promise_id, copies, slots, claims, claim_faults, per_promise
                     ) -> list[Candidate]
def compute_diff(changed: Mapping[str, tuple[bytes, bytes]]) -> DiffResult  # DiffResult(kind, text, message)
```

`collect_sources` walks the Stripped_Worktree (never following links), keeps each path that satisfies `is_source_path` and copies its bytes into the Scratch_Store before the session starts, so the base copy cannot be altered by the agent. `seed_slots` copies each base file to `candidate-<k>/<repo path>` of the Scratch_Folder for `k` from 1 to the slot count (`--per-promise` for a planter session, 1 for a Control). When `total_bytes` exceeds `SEED_LIMIT_BYTES`, nothing is seeded, `seeded` is false, and the prompt tells the agent to create each file that it changes in its slot as one whole-file write (Req 9.15).

`read_slots` reads each slot with `os.lstat` (regular files only, no link followed) and `open(..., "rb")` at most `MAX_SLOT_FILE_BYTES + 1` bytes per file. `build_candidates` applies the slot refusals of Req 9.16 and 9.10, each with the stage `slot`, in this order:

1. A slot number above `--per-promise`: every file of the slot is refused with `over the per-promise cap`.
2. A slot file whose path is not in `copies.paths`: the slot is refused with `creates a file: <path>`, with ` (test file)` added when `is_test_path(path)`. A file over the size limit is refused with `slot file too large`.
3. A slot with at least one changed file (after `normalise_edit`, different bytes from the base copy) and no claim: `no claim for this candidate`.
4. A claim whose slot has no changed file: `no change`.

Every refused file is returned in `refused_files` and written to `rejected/<Rabbit_Id>/<repo path>`. The `k` of a candidate is the slot number, so the rank is defined even when `claims.json` is unreadable.

`normalise_edit(base, edited)` brings the edit to the line endings of the base copy WHEN the base has only LF or only CRLF line endings (a base with mixed endings is left alone, and a base with no line ending counts as LF), and to the final-newline state of the base (the edit ends with a line ending exactly when the base does). It never changes any other byte.

`compute_diff` takes the changed files only (the base bytes and the normalised edit of each). It makes a private temporary folder under the system temp directory (outside the Repo and outside OneDrive), writes the base bytes to `a/<repo path>` and the edits to `b/<repo path>`, and runs, with an argument list and `cwd` set to that folder:

```
git -c core.autocrlf=false -c diff.suppressBlankEmpty=false diff --no-index --no-color --no-ext-diff --no-textconv --no-prefix a b
```

The standard output goes to a binary file that the call opens with `"wb"`, and the planter reads it back with `open(..., "rb")` and decodes it as strict UTF-8. This keeps carriage returns, which a text-mode pipe with `encoding=` would translate. Standard error is captured with `encoding="utf-8", errors="replace"`. Exit code 1 means a diff, and the headers read `diff --git a/<path> b/<path>`. Exit code 0 means `no change`. Any other exit code, or text that is not UTF-8, refuses the candidate with the message of git cut at 300 characters. The temporary folder is removed afterwards. The text then goes through `check_diff`, the history check, the duplicate check and the Proof.

### `history.py`

```python
class HistoryIndex:
    def __init__(self, repo: Path) -> None            # computes nothing yet
    def find(self, diffs: Mapping[str, str]) -> dict[str, str]    # rabbit id -> ref or commit that already holds the diff
```

`find` runs the walk of `headcount._leaked_refs` (`headcount.py:246-283`) on all the diffs of one promise in a single batch: `_matching_rabbits` over the commits that `_reachable` returns from `_start_points`, and over each tree that `_tree_points` yields (the `AUTO_MERGE` trees). The start points, the trees and the reachable set are computed once at the first call and cached for the run, because the run adds no commit. A hit refuses the candidate with the stage `history` and the reason `diff already present in repository history (<ref>)`. `headcount.py` is not edited. A parity test builds a repository in which a rabbit patch matches an older commit and checks that `find` and `run_headcount` agree.

### `prompts.py` and `agentspecs.py`

```python
SCRATCH_DIR = ".red-rabbit-scratch"                 # the one write root; relative POSIX
def witness_spec() -> AgentSpec                     # name red-rabbit-witness, tools read+write, write_root SCRATCH_DIR
def planter_spec() -> AgentSpec                     # dataclasses.replace(agents.PLANTER(SCRATCH_DIR), prompt=...)
def witness_prompt(promise: Promise, spec_rel: str, spec_files: Sequence[str],
                   source_paths: Sequence[str]) -> str
def planter_prompt(promise: Promise, spec_rel: str, spec_files: Sequence[str], source_paths: Sequence[str],
                   card_path: str | None, per_promise: int, seeded: bool) -> str
def control_prompt(mode: Literal["loud", "clean"], promise: Promise, spec_rel: str,
                   spec_files: Sequence[str], source_paths: Sequence[str], seeded: bool) -> str
STATIC_PLANTER_PROMPT: str                          # the planter prompt with the dynamic values removed
```

Both specs come out of `agents.config_dict` unchanged, so each config holds `tools: ["read", "write"]`, `excludedTools: ["shell", "web", "subagent"]`, one `fs_write` allow rule on `.red-rabbit-scratch/**`, and the shell deny rule (Req 4.6). `kirohook` gets the absolute scratch path as `--write-root`.

A prompt is built from fixed text plus these dynamic values: the Promise_Id, the verbatim Promise text, the Spec_Folder and its file names, the sorted Source_Rule paths of the worktree (the first 200, because an agent cannot list folders), and for the planter the card path and `per_promise`. Every prompt ends with the closing instruction built from `agents._closing(name)` (Req 4.9). Required content:

| Prompt | Required content |
|---|---|
| Witness | First line `Promise id: <id>`. The verbatim promise text, the spec folder with its file names, and the source paths. Write first `.red-rabbit-scratch/card.json`, an object `{"situations": [...]}` of the situations of this promise, built from these generic categories: the first call; a later call after earlier calls; the last allowed call; each boundary that the clause names, on it and just past it; empty or minimal input; each other promise's setting switched on but kept away from its own boundary. Then write exactly one file, `.red-rabbit-scratch/witness.py`, a pytest module that tests this promise only through the public interface the spec names: one example test per situation, named `test_s<k>_<words>`, each with a docstring that quotes the clause, with the inputs of other promises held neutral. Only deterministic example tests: no Hypothesis, no randomness, no real sleeping, no network, no skips, no expected failures. Write nowhere else. No other promise is named as a test target and no test file of the repository is named. |
| Planter | First line `Promise id: <id>`. The verbatim promise text, the spec folder with its file names, the source paths, and the path of `card.json` (WHEN the promise has a card). At most `per_promise` candidates. Each candidate is made by editing the seeded copies in its own slot `candidate-<k>/<repo path>` (a whole-file write or a replace edit); WHEN the slots are not seeded, the agent creates each changed file in its slot as one whole-file write. Read `card.json`: each candidate aims at a different card situation and its `situation` starts with `S<k>:` for that situation (with no card, the agent aims at the categories listed for the witness). Make the smallest change that confines the break to that situation (a limiting condition is allowed). Never edit, add or remove a comment. At most 12 changed lines in at most 2 files, all inside the slot, and no new file. One `claims.json` with one claim per candidate: `candidate` (the slot name), `bug_shape`, `situation`, `quote` (one contiguous span of one line of one criterion, copied character for character), and `shape_reason` for `other`. The 16 shape names. Write no diff. Read the spec and the source; write only into the scratch folder. No example situation, diff or criterion text. No witness and no test text. |
| Control, loud | As the planter prompt, with the one slot `candidate-1`, the comment rule and the path list, and a `claims.json` that holds one claim with `candidate` and `situation`: an edit that breaks the promise in an obvious way, for example by raising an exception at the entry of the function that implements it. |
| Control, clean | The same layout: one edit in `candidate-1` that rewrites code without changing behaviour, for example renaming a local variable or reordering independent statements, and never a comment edit. |

The static planter prompt is checked against the corpus of Req 9.6 by a test (see Testing Strategy): no sequence of 5 consecutive words (lower-cased, punctuation stripped) of it occurs in any criterion of any `requirements.md` under `.kiro/specs/` or in any description of `apps/line/acceptance-sample-b/rabbits.json`. The wording is tuned until the test passes.

### `strip.py`

```python
@dataclass(frozen=True)
class StripReport:
    deleted_files: tuple[str, ...]      # sorted repository-relative POSIX paths of every deleted file or link
    deleted_dirs: tuple[str, ...]       # folders deleted as a unit, with a trailing "/"
    deleted_hooks: tuple[str, ...]      # entries of .kiro/hooks/ deleted by delete_repo_hooks (empty for witness runs)
    @property
    def deleted_count(self) -> int
    def first(self, n: int = 200) -> tuple[str, ...]

def find_test_paths(root: Path) -> list[str]            # walk, skip the top-level .git entry, never follow links
def strip_tree(root: Path) -> StripReport               # delete, then re-walk and raise StripError on any survivor
def delete_repo_hooks(root: Path) -> tuple[str, ...]    # delete every entry under .kiro/hooks/ that the commit holds
class StripError(OSError)
```

`strip_tree` walks top-down. For each directory it asks `is_test_path(rel + "/")` and removes the whole folder (through `worktree._remove_tree`) after listing its files for the report. For each file or link it asks `is_test_path(rel)` and unlinks it, clearing a read-only bit first. Links are never followed. The `.git` entry at the top level is skipped. After the deletion the tree is walked again with `find_test_paths`; a survivor raises `StripError` that names the first one, and the session is not started (Req 5.7). The function reads no git state, so it is a pure file-system function and has a Hypothesis test at full iteration count.

`delete_repo_hooks` is called only by `run_session`, after `strip_tree` and before the session's own Kiro hook is installed and before the first status snapshot (Req 5.12). Workspace hooks of the repository fire under `--agent` (captured fact K3), so a repository hook could otherwise act inside the session. The first 200 deleted paths go into the Planter_Record next to the strip report of that session. Witness runs do not delete hooks, because no agent runs there.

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
    files: Mapping[str, bytes]          # scratch files read by exact name (witness.py, card.json, claims.json); empty unless ran
    slots: Mapping[str, Mapping[str, bytes | str]]   # planter and control only: slot name -> repo path -> bytes (or a fault text)
    escapes: tuple[str, ...]            # processes of the session tree still alive after it ended (Req 4.14)
    strip: StripReport | None

def run_session(ctx: RunContext, role: str, promise: Promise, spec: AgentSpec,
                prompt: str, wanted: Sequence[str], card: bytes | None = None,
                slot_count: int = 0) -> SessionOutcome
```

`run_session` is the only place that starts an agent. Steps:

1. `with drill.live_worktree(repo, base, entry_id, None, ledger) as handle:` creates the Stripped_Worktree. A `WorktreeError` becomes a not-started outcome. `entry_id` is `plant-<role>-<n>-<8 hex>`, at most 128 characters.
2. `strip_tree(handle.path)`; a `StripError` becomes a not-started outcome (Req 5.7). Then `delete_repo_hooks(handle.path)` (Req 5.12). The scratch folder `.red-rabbit-scratch/` is created after the deletion.
3. For a planter or control session, the base copies of the Source_Rule files are collected into the Scratch_Store (`candidates.collect_sources`), `card` (the pruned card of the promise, when it has one) is copied to `.red-rabbit-scratch/card.json`, and `candidates.seed_slots` seeds `slot_count` slots (Req 9.1, 9.15).
4. `git status --porcelain=v1 -z --untracked-files=all` is recorded as the *before* set.
5. `with procguard.exclusive_run(os.environ):` holds the Turn. Inside it, `agents.guarded_run(repo, handle.path, spec, prompt, 600, kiro_cli=prefix, hook_python=sys.executable, base_commit=base, read_root=handle.path, contained=True)`. Every session of the planter (witness, planter and control roles) passes `contained=True`: the agent process runs through `procguard.run_contained`, which re-enters the lock of the same thread without deadlock (Req 4.13). `contained=True` is also the default of `guarded_run`; the planter passes it explicitly. The timeout is passed as the integer `600` so the engine's reason reads `timed out after 600s`. The Turn is released when the `with` ends, before the next pytest run or session (Req 3.5). A `ContainError` from the wait is DID_NOT_RUN with the error quoted (Req 4.14), and an `OSError` from a missing executable is a not-started outcome.
6. The *after* set is recorded. Entries are compared as `(status, path)`. Entries inside the scratch folder, the agent config (`.kiro/agents/<name>.json`) and `kirohook.HOOK_FILE` are ignored. The probe of kiro-cli 3.5.0 showed that Kiro wrote no workspace path of its own, so nothing else joins the ignore set. Any other difference makes the outcome DID_NOT_RUN with a reason that names the changed path and discards the output (Req 4.8).
7. When `guarded_run` returned DID_NOT_RUN, `launchfail.launch_failure(exit_code, stdout, stderr)` is asked. A non-empty answer is put in front of the engine's reason, so the quoted error line (at most 300 characters) and the exit code are in the outcome (Req 4.3).
8. When the run is RAN, the wanted file names are read from the scratch folder with `os.lstat` (regular files only) and `open(..., "rb")`, at most `MAX_FILE_BYTES + 1` bytes each. The exact names `witness.py`, `card.json` and `claims.json` are wanted by name, and the slots are read with `candidates.read_slots`.
9. A platform refusal is not a model decision (Req 4.11). The outcome is DID_NOT_RUN, with the matching output line cut at 300 characters as the reason and none of the output used, when all three hold: the session ran, a file that its prompt asked for is missing (`witness.py` for the witness role, `claims.json` or every slot unchanged for the planter and control roles), and the output holds a line that starts with `red-rabbit:` (a guard refusal), a denial line that the probe recorded, or a write-tool line with `status: Failed` (probe: `[tool] status: Failed: Write File`, with `kiro-cli` exiting 0). The promise then reads `no witness` (witness role) or `did not run` (planter role). The match is made on the prefix and the status text, never on the rest of the refusal text (the probe saw a garbled character in that text on Windows).
10. After the run, `procguard.escapes_pending()` is read. Any entry that the session added is stored in `escapes` and in the Planter_Record, and the pipeline sets its stop reason from it, so no further session starts (Req 4.14).
11. Leaving the `with` removes the worktree and its live entry. A `handle.removal_error` is copied to the context so the pipeline can stop (see Error Handling).

`launched` is `AgentRun.launched`. A session refused before the launch (a `WorktreeError`, `StripError`, a failed preflight, a hash mismatch, a `ContainError` before the launch) is not counted. A launched session that timed out or answered DID_NOT_RUN is counted.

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

The worktree is stripped before anything is written (Req 5.13), and in a proof worktree after the patch is applied, because `test_w<n>.py` and `conftest.py` are themselves test paths. The folder `<worktree>/.rr-witness/` then holds the witness files, a planter-owned `pytest.ini` that holds `xfail_strict = true` and nothing else (Req 7.12), and a planter-owned `conftest.py` that registers and loads a Hypothesis profile with `deadline=None`, `database=None` and the `too_slow` health check suppressed (guarded by an import check, so a missing Hypothesis is not an error). One pytest run is:

```
[sys.executable, -m, pytest, -c, .rr-witness/pytest.ini, --rootdir, .rr-witness, --confcutdir, .rr-witness,
 -p, no:cacheprovider, -q, -rfEsxX, --hypothesis-seed=0, --junitxml=<temp>/w.xml, .rr-witness/<file>]
```

The environment is `build_gate_env(os.environ, scratch)` with `pin_cwd(env, worktree)`, `PYTHONPATH` set to `gate._import_roots(worktree.resolve())` joined with `os.pathsep`, `PYTHONHASHSEED=0` and `PYTHONDONTWRITEBYTECODE=1`. The cwd is the worktree, so a witness that opens a source-relative file behaves as the gate's tests do. Because the tree is stripped, a witness that imports a test module or helper of the project fails at import and is invalid. The call is `run_contained(cmd, worktree, env, timeout)`; `None` means a timeout and a `ContainError` propagates to the caller. The runner reads the junit file itself: `SeededPytestGate._read_junit` (`gate.py:319-336`) drops skipped cases, so `skipped` counts the `<skipped>` elements directly (an expected failure is reported as skipped by pytest, and an unexpected pass is a failure under `xfail_strict`), the failing ids and `executed` come from the other elements, and `deselected` is read from the summary line of the output. `selected = executed + skipped + deselected`.

```python
def check_witness_source(data: bytes) -> str | None
    # None when fine; else "not valid UTF-8" | "larger than 65536 bytes" | "does not parse: <msg>" | "no test function or class"
def check_card(data: bytes | None) -> list[str] | None
    # the situations when the card is valid (Req 6.9), else None; never an error
def judge_validity(runs: Sequence[WitnessRun]) -> tuple[bool, str]
    # valid only when there are 3 runs, each exit 0, executed >= 1, skipped == 0, deselected == 0, not timed out
def prune_eligible(runs: Sequence[WitnessRun]) -> bool
    # at least one test failed in at least one run, every run exited 0 or 1, no skip, no deselect, no timeout
def prune_witness(source: str, failing_ids: Sequence[str]) -> PruneResult
    # (new source, pruned ids, or a fault such as "cannot prune: <id>" or "no test left after pruning")
def prune_card(card: Sequence[str], pruned_test_names: Sequence[str]) -> list[str]
def judge_combined(run: WitnessRun, module_of: Mapping[str, str]) -> tuple[bool, tuple[str, ...]]
    # (green, positions of witnesses whose tests failed)
```

`check_witness_source` decodes UTF-8, rejects a size above 65,536 bytes, calls `ast.parse`, and requires a top-level function whose name starts with `test_` or a top-level class whose name starts with `Test` (Req 6.5). `check_card` accepts UTF-8 JSON with the key `situations` whose value is a list of 1 to 30 strings, each a single line of at most 200 characters. A missing or invalid card never invalidates the witness, and the planter then gets no card (Req 6.9). `judge_validity`, `prune_eligible`, `prune_witness`, `prune_card` and `judge_combined` are pure.

Pruning (Req 7.8 to 7.11). When `judge_validity` is false on the three runs of the original file and `prune_eligible` is true, `prune_witness` parses the source with `ast`, maps each failing id (`<file>::<function>[<param>]` or `<file>::<Class>::<method>`) to a top-level function or to a method of a top-level `Test` class, and deletes those nodes from the first decorator line through `end_lineno`, keeping every other byte (the source is split on `\n`, `\r\n` and `\r` only, the way the parser counts lines). A parametrized id deletes its whole function, and a class left with no method is deleted too. A failing id that maps to no such node, a run with exit code 2 to 5 (including a collection error), a timeout, or a file with no test left makes the witness invalid (`cannot prune: <id>` or `no test left after pruning`). The pruned file must then give three fresh green runs, each in its own fresh stripped worktree, with at least one test executed. The pruned file is the Valid_Witness. The original goes to `witnesses/original/`, and the record lists each pruned test id with its first failure line. `prune_card` drops the k-th card situation when every test named `test_s<k>_<words>` was pruned, and keeps the whole card when the tests do not follow that naming. After the validity of every witness is known, the combined run of Stage C (Req 7.5, 7.6) runs; the second combined run is skipped when no witness is left, and the state is then treated as not green.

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
    covered: tuple[str, ...]             # Promise_Ids of the other promises whose witness ran
    uncovered: tuple[str, ...]           # Promise_Ids of the other promises with no Valid_Witness
    base_green: bool
    did_not_run: str                     # "" or the ContainError / StripError reason

@dataclass(frozen=True)
class ProofVerdict:
    kind: Literal["rabbit", "refused", "collateral", "did_not_run"]
    stage: str                           # "apply" | "own witness" | "isolation" | "base" | "did not run" | ""
    reason: str
    checks: dict[str, str]               # applies, own_witness_fails, isolation, base_is_green: pass | partial | fail | not run | did not run
    collateral: tuple[OtherOutcome, ...]

def judge_proof(p: ProofInputs) -> ProofVerdict                 # pure
def run_proof(ctx, candidate, witnesses) -> ProofVerdict        # worktree + pytest around judge_proof
```

`judge_proof` applies the rules in this order:

1. `did_not_run` set: kind `did_not_run`, no check after the failed one is marked `pass`.
2. `applies` false: `refused`, reason `patch did not apply: <git message>`.
3. Own witness: pass only when `exit_code == 1`, `executed >= 1` and `failing_test_ids` is non-empty. A timeout of the own witness is `refused` with `own witness timed out`. Any other exit (0, 2, 3, 4, 5) is `refused` with `own witness did not meet the failure checks` and the exit code.
4. Isolation: pass only when every other witness has `ok` (exit 0, all selected tests executed). A timeout of an other witness counts as a failure of that witness. Otherwise `collateral`, listing the tripped witnesses with their test ids. WHEN `uncovered` is not empty and every covered witness is `ok`, the check result is `partial`, which counts as a pass for the decision (the Rabbit is written) and shows in the record that some promises had no witness (Req 10.15).
5. `base_green` false is refused with the stage `base` (Req 10.14). It cannot happen once Stage C passed, and the check is `pass` for every candidate that is judged.
6. Kind `rabbit` only when all four checks are `pass` (`partial` for isolation counts as a pass).

`run_proof` opens `drill.live_worktree(repo, base, entry_id, diff_text, ledger)`. A `PatchApplyError` fills `ledger.plant_errors[rabbit_id]` and gives `applies = False`; the candidate is still added to the Headcount_Record because a worktree was created and a patch tried. On success it adds the id to `ledger.planted_ids`, strips the patched worktree with `strip_tree` (a `StripError` gives `did_not_run`), places all valid witnesses in `.rr-witness/`, runs the own witness first, stops when it does not fail, and otherwise runs every other witness (one pytest run each). A `ContainError` or a `StripError` becomes `did_not_run` (Req 10.10), while a pytest timeout is judged by rule 3 (own witness) or rule 4 (other witness). The run of the proof also records the `covered` and `uncovered` lists. Before a candidate reaches `run_proof`, the pipeline computes `replay._patch_id` of its diff, and a candidate whose patch id equals that of an earlier Rabbit of the same promise is refused with the stage `duplicate`, naming that Rabbit (Req 10.13); the earlier Rabbit is the one proven first, in slot order.

### `mutations.py`, `contextcheck.py` and `neutral.py` (the semantics round)

`mutations.py` is the grammar (Requirement 18). `Proposal(path, line, rule, index, value, to, old, new)` is the only thing a model gives; `proposal_fault` checks its shape and `build_edit(base, proposal, allowed=...)` returns a `BuildResult(ok, reason, edited, line, end_line, rule, clean)`. The build finds the target nodes with `ast`, computes byte spans from the line starts (a BOM, CRLF, a lone CR inside a triple-quoted string and tabs are handled), replaces one span, re-parses, and compares `ast.dump` of the edit with `ast.dump` of a deep copy of the base tree with the one intended change. Any difference refuses the build. The text it can place is a digit run, an operator word of `_COMPARE_TEXT` or `_BINARY_TEXT`, `not (`, `pass`, parentheses or a fresh identifier. `rename_local` refuses a name that starts and ends with `__` (a local `__class__` breaks zero-argument `super()` and no node reveals it), a keyword, a dynamic name lookup in the function, and a `new` already used in the module.

`recognise(base, edit, allowed)` rebuilds a free-form slot edit from the grammar, or returns None. Caps: `MAX_NUM_HINTS = 16` (deduplicated), `MAX_BUILD_CALLS = 256`, `MAX_LINE_GROWTH = 80` bytes per changed line, 12 changed lines. It returns None when the line counts differ and compares lines by position, so it runs no `SequenceMatcher`. A rename needs exactly one new identifier and tries only old identifiers that are gone from the new lines.

`diffcheck.admit_edit(sources, path, proposal=..., edit=..., mode=...)` builds (or recognises) the edit, then calls `contextcheck.check_context(sources, path, lo, hi)`. `diffcheck._changed_blocks` trims the common prefix and suffix and returns None (refused, stage `mutation`) for a middle of more than `MAX_MIDDLE_LINES = 24` lines in either file; only the middle goes to `SequenceMatcher`.

`contextcheck.py` builds the slice and returns a verdict. Refused (stage `semantics`): reads of argv, `sys.modules`, the environment, pytest and runner modules, frames and inspection, paths and `__file__`, `eval`, `exec`, `__import__`, `globals`, and strings that name the runner. Noted and kept as `unverified`: clocks, random state, a `getattr` with a computed name, and anything unresolved (third-party module, unknown name, slice over 400 units, unparsable module that may hold callers). Aliases, module variables, same-module and cross-module helpers, inherited methods, decorators, defaults, lambdas, comprehensions and branches that were in the code before the edit are followed. A parse error fails closed.

`witnessrun.read_failures` keeps per failing case the id, kind, phase and the first message line, passed through `redact.redact` and cut to 300 characters. `neutral.py` holds `ReplayRun`, `judge_replay` (reproduced only when the base satisfies the witnessed inputs and the patched tree does not) and `replay_rabbit`. No adapter ships, so each rabbit keeps the claim `witness failure` and `replay: not replayed`. Names are neutral: `caught` and `escaped` are observed results.
### `controls.py`

```python
@dataclass(frozen=True)
class ControlResult:
    mode: Literal["loud", "clean"]; rabbit_id: str; promise_id: str
    valid: bool; reason: str            # clean: valid is always False
    semantic_status: Literal["unverified"]; situation: str
    diff_check: DiffCheck | None
    proof: dict[str, str]
    arms: dict[str, str] | None          # clean only: {"examples": verdict, "full": verdict}

def judge_loud(diff: DiffCheck | None, p: ProofInputs) -> tuple[bool, str]        # pure
def judge_clean(diff: DiffCheck | None, changed_lines: int, witnesses_green: bool,
                arms: Mapping[str, str]) -> tuple[bool, str]                        # pure; True = observation complete
def run_controls(ctx, first_valid: Promise, witnesses) -> list[ControlResult]
```

The control promise is the first selected promise in position order that has a Valid_Witness. Each Control session writes one slot `candidate-1` and a `claims.json` with one claim (`candidate`, `situation`); the slot checks, the git-computed diff, the `check_diff` and the history check of Requirements 9.15 to 9.17, 8.11 and 8.12 run on it before any worktree is created. A loud control is valid when the diff passes `check_diff`, the patch applies and the own witness fails as in the proof (no isolation, Req 13.5). A clean control is a complete observation when the diff passes `check_diff`, its post-image differs from its pre-image in some hunk (Req 8.11, 13.4), every Valid_Witness is green with the patch applied, and both `examples` and `full` answer CAUGHT or ESCAPED. Every clean entry has `valid: false` and `semantic_status: unverified` (see "Controls"). The arms are run with `drill.run_gate_with_baseline(repo, base, arm, 0, [(rabbit, diff)], ledger)`, so the baseline, the live worktree, the repository watch and the `planted_ids` bookkeeping are the drill's own. A red baseline gives DID_NOT_RUN and the clean control is incomplete with that reason.

### `usage.py`

```python
USAGE_ARGS = ("chat", "--no-interactive", "--trust-workspace", "/usage")
USAGE_TIMEOUT = 60

@dataclass(frozen=True)
class CreditReading:
    text: str | None                              # shown text cut at 500 characters; None when nothing could be read
    figures: Mapping[str, tuple[float, float]]    # name -> (used, total); empty when nothing could be parsed
    reason: str | None                            # why text or figures are missing

def parse_credits(text: str) -> dict[str, tuple[float, float]]    # pure; strips ANSI; never raises
def read_usage(ctx) -> CreditReading
def credits_used(before: CreditReading | None, after: CreditReading | None
                 ) -> tuple[dict[str, float], float | None]       # (per-name differences, their sum or None)
```

`parse_credits` strips ANSI escapes and reads two line shapes, each with optional thousands commas: `<name>: <used>/<total> credits used` gives the figure `<name>`, and a line that starts with `Credits (<used> of <total>` gives the figure `plan`. It returns the empty mapping when neither shape is found. `read_usage` runs under the same containment as a session: `containment.verify`, a live entry `plant-usage-<hex>` that names an empty temp folder, the Turn (through `run_contained`), the environment of `build_gate_env`, an empty temp folder as the working directory (no project agents, hooks or git), the 60 second timeout, and `launch_failure` on the result. A launch failure, a timeout, a `ContainError` or text without a figure gives a reading with `reason` and, where the text exists, the text. The reading never stops the run. `credits_used` returns, for each name that both readings hold, `after - before`, and their sum. The sum is `None` when a name is missing from either reading, when either reading is `None`, or when any difference is negative. The per-name differences are stored next to the sum (Req 14.4). The tests pin the driver's `p1` text: the `plan` figure stays 32.50 while the `kiroween2026` figure moves, so the sum is the 0.49 that moved.

### `states.py`

```python
@dataclass(frozen=True)
class PromiseFacts:
    selected: bool
    witness_session: Literal["not run", "ran", "did not run"]
    witness_file_present: bool
    witness_valid: bool
    witness_reason: str
    validity_did_not_run: str          # "" or the ContainError / StripError reason of a validity or combined run
    planter_session: Literal["not run", "ran", "did not run"]
    planter_reason: str
    rabbits: int
    collateral: int
    other_proofed: int                 # candidates that reached the proof and were not rabbits or collateral
    unjudged: int                      # proofs that did not reach a verdict
    stopped: str                       # "" or why the run stopped (removal failure, escaped process, crash)

def promise_state(f: PromiseFacts) -> tuple[str, str | None, str]     # (state, reason_code, reason); pure and total
```

Precedence, first match wins:

1. `not selected`
2. `did not run` (the run stopped)
3. `did not run` (a `ContainError` or `StripError` in the validity or combined runs)
4. `no witness` (the session did not run, or no file)
5. `witness invalid`
6. `did not run` (the planter session)
7. `valid rabbits` (when `rabbits >= 1`)
8. `did not run` (an unjudged candidate)
9. `all rabbits collateral` (when `collateral >= 1` and every candidate that reached the proof was collateral)
10. `no rabbit bred`

A double-red base commit is not a stop: Stage C marks each remaining witness invalid with the reason of Req 7.6, so those promises read `witness invalid` by rule 5. The reason text carries the detail (quoted launch error, first failing test id, counts of unjudged candidates).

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
def load_not_tested(folder: Path, criteria: Sequence[Promise], requirements_sha256: str,
                    base_commit: str) -> NotTestedLoad     # NotTestedLoad(not_tested: dict[str, str], notices: tuple[str, ...])
```

`load_not_tested` returns an empty `not_tested` and no notice when `folder/planter-record.json` does not exist. Otherwise it reads UTF-8, calls `loads`, and returns `{promise_id: "<code>: <reason>"}` for each entry whose state is NOT TESTED and whose id is a criterion of the spec (just `<code>` when the reason is empty). A file that is unreadable, not UTF-8, not JSON or not in the record shape raises `InputError` that names the file; `drillcmd.run_drill` turns that into exit code 2 (Req 15.7). A `run.requirements_sha256` that differs from `requirements_sha256` (the hash of the Requirements_File bytes the drill read) also raises `InputError`, naming both hashes and the file (Req 15.9). A `run.base_commit` that differs from `base_commit` adds one notice that names both commits, and the drill continues (Req 15.10). The module imports nothing from the other planter modules, so `drillcmd` can import it.

### `headcountrec.py`

```python
def build_headcount_record(plan, ledger, candidates, remote_snapshot, repo_files_sha256,
                           started_at, ended_at) -> DrillRecord
```

The arithmetic is spelled out under "Data Models". The module builds the rabbit list, `plant_errors` and `skipped_rabbit_ids` itself from the ledger and the candidates, and never calls `drillcmd.skipped_ids`, which keeps plant errors out of `skipped_rabbit_ids` (see the research summary). The result goes through `drill_record_from_dict(drill_record_to_dict(r))` in memory, so the same validation as a stored record applies, before `run_headcount`.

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
        for p in selected: stage_witness(ctx, p)             # session, structural check, card check, 3 runs, prune, 3 fresh runs
        if valid witnesses:
            stage_combined(ctx)                              # R7.5, R7.6; may set ctx.stop = "base red"
        if not ctx.stop:
            for p in selected with a valid witness: stage_planter(ctx, p)   # session, slots, computed diffs, claims, quote, diff check, history, duplicate, proof
            if plan.controls and valid witnesses: stage_controls(ctx)
        if ctx.sessions_started: ctx.usage_after = read_usage(ctx)
    finally:
        errors = drillcmd.cleanup_captured(ctx.ledger, repo)     # every path attempted, failures captured
        hc = run_headcount(repo, build_headcount_record(...)) or HeadcountError
        outcome = assemble(ctx, errors, hc)
        write (success, or record only on failure)
        shutil.rmtree(scratch_store, ignore_errors=True)
```

A removal failure or a process that escaped a contained session (`procguard.escapes_pending()` shows a new entry) sets `ctx.stop` at once, so no further session starts after a worktree stayed behind or a process survived (credits are not spent on a run that will exit 1). The stages after the stop are marked `did not run`. The base-red case of Req 7.6 is not a stop in this sense: it ends the planter stage and the promises read `witness invalid`.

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
| `drillcmd.py` | `prepare` calls `plantrecord.load_not_tested(args.rabbits, spec.criteria, requirements_sha256, base_commit)` after `load_rabbits`, with the hash of the Requirements_File bytes and the Base_Commit that it has already read. `DrillPlan.not_tested` and `DrillPlan.notices` carry the result, `assemble_record` stores `not_tested`, and `execute` prints each notice. A rabbit folder with no `planter-record.json` gives `{}`, so the command behaves as before (Req 15.6). An invalid file or a `requirements_sha256` mismatch is an `InputError`, exit code 2 (Req 15.7, 15.9), and a different `base_commit` is a notice only (Req 15.10). `drillcmd` still exits 2 on a Rabbit_Folder whose `rabbits.json` has no entry (`manifest.py:111-113`, Req 11.9). |
| `mapview.py` | In the branch that today builds `CellView("no rabbit", ...)`, a promise that is in `record.not_tested` gets `CellView("NOT TESTED", 0, 0, 0, (), note=<reason>)` in every gate column, and its `RowView.not_tested` is the reason. A promise that has a rabbit takes the old branch, so its entry is ignored (Req 15.2). |
| `maptext.py` | After the lines of a row whose `RowView.not_tested` is non-empty, one line `not tested: <reason>`, indented under the criterion column, cleaned of control characters and cut with `...` so it is at most 100 characters (both the table and the stacked layout). |
| `maphtml.py` | A cell with a `note` is rendered as `<td><details><summary>NOT TESTED</summary><p>reason: ...</p></details></td>`, with the reason passed through `esc`. A cell without a `note` renders as before. |

`promisemap.py`, the gate ratings and the gate lines do not change: a NOT TESTED row has no rabbit, so no tally moves. The label `NOT TESTED` is 10 characters and fits the 12-character gate column.

### Controls

A Control is a diff whose drill verdicts are recorded: a loud control is intended to be caught by every gate, and a candidate clean control is intended to preserve behaviour, with its semantic status unverified. It cannot sit in the top-level `rabbits.json`, because the manifest has three keys and no marker, and because a Control would be mixed with the ordinary rabbits. So a retained Control is written to `controls/` as a second, complete Rabbit_Folder, and each Control also has an entry in the Planter_Record.

The three markers of Req 13.10 are:

1. **The folder.** `controls/` exists only for Controls. It is a separate output set; it is not what identifies a Control to the drill or the map.
2. **The id.** `ctl-loud-1` and `ctl-clean-1`. A rabbit id that starts with the case-sensitive prefix `ctl-`, or a stored description that starts with the case-insensitive prefix `control `, marks a recognized control. `drillcmd.execute` prints the controls notice after the existing `drill complete` line when a recognized control is present: a loud control is intended to read caught, clean controls are unverified and their verdicts are observations, and strength ratings and tallies exclude controls. The notice is followed by `Excluded rabbit ids: <sorted ids>`. Observed cell verdicts, counts and details stay in the map.
3. **The description.** `control loud: <text>` or `control clean (unverified): <text>`. It reaches the drill record as the rabbit claim, and the HTML map shows it in the cell detail. A retained clean description holds the situation before the finding or reason, within the 300-character description limit.

How a person reads the result is in `planter/README.md` (Req 13.10): `python -m redrabbit drill --rabbits <Out_Folder>/controls ...` is a second command; a loud row is intended to read `caught` in every gate column, and a candidate clean row shows the observed verdicts and remains unverified. With the default gates it needs `--confirm-credits` (the `reviewer` gate starts `kiro-cli`); with `--gates examples full` it spends no credits.

Control observations (Req 13.6, 13.9). `ControlResult` and `ControlEntry` carry `semantic_status`, whose only supported value is `unverified`: the product has no human control sign-off mechanism, and neither green witnesses nor gate verdicts establish behavioural preservation. Both also carry `situation`, kept apart from the finding or refusal `reason`. Loud controls keep their operational validity checks, and automated clean controls have `valid: false`. `expected_verdict` stays `CAUGHT` for loud and `ESCAPED` for candidate clean and states intent, not verified semantics. The boolean of `judge_clean` means the observation is complete: it keeps the diff, non-no-op, witness-green and run-prerequisite checks, counts both `ESCAPED` and `CAUGHT` arm outcomes as completed observations, and counts a missing, `DID_NOT_RUN` or unknown outcome as incomplete with its reason. It accumulates the outcomes of both arms instead of returning before a caught finding is recorded. A caught arm contributes `the <arm> arm caught a control not proven clean`, and the other arm's refusal cause is kept within the existing reason-length bound.

`_one` records the witness and arm results as observed and assigns a controls path when the observations complete or any measured arm says `CAUGHT`, including `CAUGHT` paired with `DID_NOT_RUN`. An incomplete run keeps its proof-stage marker and refusal reason, and retention does not claim completion. A control with an invalid diff, a red witness, or neither a complete observation nor a caught finding keeps its refusal evidence. No candidate admission or execution boundary is weakened. `pipeline.stage_controls` retains a diff by the controls path, not by `valid`. `_control_entries` and `write_out_folder` export retained clean entries although `valid` is false, while keeping the existing loud exports; a caught control is absent from the rejected diffs and stays in the control manifest. Controls remain outside the ordinary top-level rabbit manifest. Recognized controls are excluded from gate ratings and tallies in the console, text and HTML maps, the render output and the site reports; a controls-only run has no strength summary and a mixed run rates the ordinary rabbits only.

Loading. `_control_to` writes `semantic_status` and `situation`. `_control_from` accepts an old entry that lacks `semantic_status`, defaults it to `unverified`, and forces a clean `valid: true` to false without changing the input dictionary or its proof, arms, reason and path. It reads the mode with a strict choice of `loud` or `clean`, so any other mode is refused. A missing `situation` loads as the empty string, and a situation longer than 200 characters, a nonempty blank one or a multiline one is refused with an error that names `record.controls[n].situation` and does not echo the value. An unsupported `semantic_status` (null and booleans included) is refused, and the other strict-schema checks stay in force. The record version remains 1: a new reader accepts old records, and an older strict reader can refuse the new fields. Reserialization of an old record adds the status and normalizes the clean flag without rewriting the source file.

## Data Models

### Folder layout

```
<Out_Folder>/
  p1-AC-1-r1.diff  p1-AC-1-r2.diff  p3-AC-3-r1.diff ...      # Rabbits only, byte-exact
  rabbits.json                                                 # slice format, written last
  planter-record.json                                          # version 1
  witnesses/
    test_w1.py  test_w3.py ...                                 # Valid_Witnesses (after pruning), named by Promise_Position
    card_w1.json  card_w3.json ...                             # pruned Promise_Cards of the Valid_Witnesses
    original/
      test_w1.py  card_w1.json ...                             # every Witness_File as the agent wrote it, before pruning
    invalid/
      test_w2.py  card_w2.json ...                             # Witness_Files (and cards) that failed a check
  rejected/
    p1-AC-1-r3.diff  p2-AC-2-r1.diff  ctl-clean-1.diff ...     # refused, Collateral and invalid-Control diffs
    p2-AC-2-r2/retry/_core.py ...                              # slot files of a refused slot: <Rabbit_Id>/<repo path>
  controls/                                                    # only when at least one Control is valid
    ctl-loud-1.diff  ctl-clean-1.diff
    rabbits.json                                               # slice format, controls only
```

`manifest.load_rabbits` globs the top level only, so `witnesses/`, `rejected/` and `controls/` are never read as rabbits by a drill of the Out_Folder. A folder that holds no rabbit still loads as an error: a drill on `{"rabbits": []}` exits 2 (`manifest.py:111-113`, Req 11.9).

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
      "candidate": "candidate-1",
      "bug_shape": "change_numeric_literal",
      "situation": "S1: one input class or one edge, on one line, at most 200 characters",
      "quote": "one contiguous span of one criterion line, copied character for character"
    },
    {
      "candidate": "candidate-2",
      "bug_shape": "other",
      "shape_reason": "why none of the 15 named shapes fits, on one line",
      "situation": "...",
      "quote": "..."
    }
  ]
}
```

The agent never writes a diff. A Control session writes the same file with one claim that holds only `candidate` and `situation`.

| Field | Type | Rule |
|---|---|---|
| `candidate` | string | Matches `candidate-[0-9]{1,3}`; names a Candidate_Slot of the scratch folder; named by one claim only. |
| `bug_shape` | string | One of the 16 Glossary names. |
| `shape_reason` | string | Required and non-empty for `other`; ignored for other shapes. |
| `situation` | string | Non-empty, one line, at most 200 characters. |
| `quote` | string | Single line, one contiguous span of one line of the Criterion_Body, at least 3 words (or all the words of a shorter body), backticks and asterisks ignored in the comparison. Checked by `check_quote`, not by the parser. |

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
| `strip.witness`, `strip.planter`, `strip.validity`, `strip.proof` | `{deleted_count, deleted_first_200, deleted_dirs, deleted_hooks_first_200}` or `null` when no run of that kind started. `witness` and `planter` are the session worktrees (`deleted_hooks_first_200` holds the repository hook entries removed there), `validity` covers the validity and combined runs, and `proof` covers the Proof and Control runs (Req 5.10, 5.12, 5.13). |
| `promises[]` | One entry per Promise of the Requirements_File, in position order (below) |
| `controls` | `null` without `--controls`, else a list of control entries |
| `sessions[]` | `{role, promise_id, agent, launch_args, result, launched, reason, duration_seconds, output_excerpt, escapes}`; `launch_args` has the prompt replaced by `sha256:<hex>`; `result` is `ran` or `did not run`; the excerpt is cut at 2,000 characters; `escapes` lists the processes of the session tree that were still alive after it ended (usually empty) |
| `cost.sessions_started` | `{witness, planter, control, total}` counted from `launched` |
| `cost.credit_readings` | `{before, after}`, each `{text, figures: {<name>: {used, total}}, reason}` or `null`. `after` is `null` when no session started. |
| `cost.credits_by_name`, `cost.credits_used` | The per-name differences (after minus before) and their sum, or `null` for the sum (Req 14.4) |
| `cost.usage_args` | The arguments used for the reading |
| `headcount` | `{result: passed or failed or not run, planted_count, counted_back_count, message}` |

`isolation_notes` text: "Test paths (rule version 1) are deleted from the disk of each agent worktree before its session, and from every witness run worktree. The repository's own .kiro/hooks entries are deleted from each agent worktree. Not covered: the worktree's .git entry links to the Repo, and reads outside the worktree are refused by the Kiro hook, which Kiro treats as no block if the hook cannot start; example code inside docstrings, comments and non-test documents of the source; what the model learned in training; non-test files that quote tests. On kiro-cli 3.5.0 (22 Nov 2026) a read_file of a ~ path to a file outside the worktree succeeded and returned the file content before the read check existed; the read check now refuses ~, $ and % forms and any path outside the worktree."

`promises[]` entry:

| Field | Content |
|---|---|
| `promise_id`, `position`, `text` | As the parser returned them |
| `state` | `valid rabbits` or `NOT TESTED` |
| `reason_code`, `reason` | `null` and `""` for `valid rabbits`; a code from `REASON_CODES` and the detail for NOT TESTED |
| `witness` | `null` or `{file, original_file, sha256, valid, invalid_reason, runs: [RunSummary x3], pruned: [{test_id, first_failure_line}], pruned_runs: [RunSummary x3] or null, card: {file, situations} or null, combined: RunSummary or null}` |
| `rabbits[]` | Rabbit entries (below). Never empty when the state is `valid rabbits`. |
| `rejected[]` | `{rabbit_id, promise_id, stage, reason, collateral: [{promise_id, witness_file, failing_test_ids}], path}`; `stage` is one of `slot`, `claims`, `quote`, `diff check`, `history`, `duplicate`, `apply`, `own witness`, `isolation`, `base`, `did not run`; `path` is `rejected/<id>.diff`, `rejected/<id>/` (slot files) or `null` when nothing was kept |

Rabbit entry: `{rabbit_id, promise_id, diff, slot, bug_shape, shape_reason, situation, quote, quote_given, witness_file, witness_before: {result: "passed", runs: [RunSummary x3]}, witness_after: {result: "failed", exit_code, failing_test_ids}, proof: {applies, own_witness_fails, isolation: {result, covered, uncovered, others: [{promise_id, witness_file, exit_code, outcome}]}, base_is_green}}`. Each proof check result is `pass` for a Rabbit, except that `isolation.result` is `partial` when `uncovered` is not empty (a pass with a gap; `partial` counts as a pass for the decision, Req 10.15). `quote` is the exact span of the Promise text of the same entry, widened over adjacent backticks and asterisks, and `quote_given` is the text the agent gave.

`RunSummary`: `{exit_code, tests_selected, tests_executed, failing_test_ids, outcome, duration_seconds}`; `outcome` is `green`, `red`, `timeout` or `did not run`.

Control entry: `{kind: "control", mode, rabbit_id, promise_id, expected_verdict: "CAUGHT" or "ESCAPED", valid, semantic_status: "unverified", reason, situation, diff_check, proof, arms, path}`.

### Headcount_Record

| `DrillRecord` field | Value |
|---|---|
| `base_commit`, `spec_file`, `spec_hash` | Base_Commit, Repo-relative Spec_Folder, SHA-256 of the Requirements_File |
| `rabbits` | One `CodeRabbit` per Candidate or Control for which a worktree was created and a patch tried (applied or not): `rabbit_id`, `promise_id`, `patch` (the exact diff text), `patch_id` (`replay._patch_id`), `claim` = the manifest description, `situation`, `status="planted"`. A Candidate refused before a worktree is created (a slot, claim, quote, Diff_Check, `history` or `duplicate` refusal) is not listed. |
| `planted_count` | `ledger.planted_count`: ids whose patch applied in at least one worktree |
| `plant_errors` | `ledger.plant_errors` |
| `skipped_rabbit_ids` | Ids of listed candidates whose patch did not apply anywhere. Built by `headcountrec.py` itself, so these ids are also in `plant_errors` (the drill's `drillcmd.skipped_ids` would keep them out, which is why it is not called). |
| `worktree_paths` | `ledger.worktree_paths` (every worktree: stripped, validity, combined, proof, control) |
| `answers`, `baseline_answers` | `{}` and `ledger.baseline_answers` (the two arms of a clean control) |
| `commands`, `reviewer_answers_present`, `reviewer_settings` | `ledger.commands`, `False`, `None` |
| `remote_snapshot`, `repo_files_sha256`, `repo_files_excluded` | Taken before the first worktree; `[]` because the Out_Folder is outside the Repo |
| `criteria`, `not_tested` | The spec criteria, `{}` |
| `started_at`, `ended_at`, versions | From the run |

Then `counted_back = len(rabbit ids) - len(skipped)` and the headcount compares it with `planted_count`.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: the criteria that say a rabbit is real (10.3 to 10.7, 11.8, 12.6, 13.8) are one invariant about what may enter `rabbits.json`, so they form Property 1. The criteria on paths in a diff (8.2, 8.5, 8.8, 8.9) collapse into Property 2, and 8.4 and 8.7 into Property 3. The record rules (10.8, 10.9, 12.3 to 12.5, 12.13, 12.14) are one statement about promise states, Property 4. The deletion criteria (5.6, 5.8, 5.9) are Property 5. The computed-diff criterion (9.17) is Property 21. Criteria that only fix a text or a field (1.1 to 1.5, 4.1, 4.2, 4.6, 12.1, 12.2) are examples and appear in the Testing Strategy, not here.

### Property 1: Every rabbit is fully proven, and nothing else is written as one

*For any* set of candidates with any outcomes (slot checks, diff check result, quote result, history result, duplicate result, patch result, own-witness result, other-witness results, did-not-run) and any controls, every entry of the written `rabbits.json` names a candidate whose slot checks and diff check passed, whose quote is a substring of its criterion, whose diff is not in the repository history and not a duplicate, whose patch applied, whose own witness exited 1 with a failed test, whose every other Valid_Witness exited 0 with all selected tests executed, and for which the base commit was green; and no refused candidate, no Collateral candidate, no candidate that did not reach a verdict and no Control appears in `rabbits.json`, in the top level folder, or among its `*.diff` files. At the end-to-end level the diffs written to the folder are re-applied in fresh stripped worktrees and the written `witnesses/` files are run there by the test itself, so the property does not rest on the planter's own verdicts.

**Validates: Requirements 8.12, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.10, 10.13, 10.14, 11.5, 11.8, 12.6, 13.8**

### Property 2: The diff check never accepts a path outside the source rule

*For any* diff text, `check_diff` accepts it only when every path read from its `diff --git`, `---`, `+++`, `rename from`, `rename to`, `copy from` and `copy to` lines satisfies `is_source_path`. In particular *for any* diff that names a test path, a spec, anything under `.kiro/`, a configuration, packaging or CI file, a file that is not `.py`, or a path with `..`, an empty component, a drive letter, a backslash or an absolute form, in any mix of upper and lower case, `check_diff` refuses it and the reason names the path. Replacing one path of an accepted diff with a path that fails the source rule makes the diff refused.

**Validates: Requirements 8.2, 8.5, 8.8, 8.9, 8.10**

### Property 3: An accepted diff is narrow and plain

*For any* diff text, `check_diff` accepts it only when the text is UTF-8 that ends with a line feed and starts with `diff --git`, it holds at least one hunk whose counts match its lines, at least one hunk has a post-image that differs from its pre-image and no hunk is a no-op, it changes at most 2 files and at most 12 added and removed lines together, and it creates, deletes, renames, copies, changes the mode of, or links no file and holds no binary patch and no quoted path. Any diff that breaks one of these (the generators include hand-made no-op and inverted texts, an empty text and a wrong hunk count) is refused with a reason that names the construct, `no change`, `no-op hunk` or `not narrow`.

**Validates: Requirements 8.4, 8.6, 8.7, 8.11**

### Property 4: Every promise appears exactly once with a state and a reason

*For any* Requirements_File with any number of promises, any `--promise` selection and any mix of stage outcomes (session did not run, no file, invalid witness, unjudged candidates, all collateral, valid rabbits), the Planter_Record holds exactly one entry for each Promise_Id in Promise_Position order, and the entry's state is `valid rabbits` with a non-empty rabbit list, or `NOT TESTED` with exactly one reason code from the fixed set. A promise that is not selected is `NOT TESTED` with `not selected`. A promise with a rabbit is never NOT TESTED, and a promise whose every judged candidate was Collateral is `all rabbits collateral`. The reason code follows the ten-step precedence of `promise_state`, first match wins.

**Validates: Requirements 10.8, 10.9, 12.3, 12.4, 12.5, 12.13, 12.14**

### Property 5: A witness writer's worktree holds no test path

*For any* file tree (any depth, any names, with test directories, test file names, `.kiro/red-rabbit/` content, links and read-only files), after the strip the walk of the tree finds no path that `is_test_path` calls a test, every path that `is_test_path` does not call a test and that does not lie under a deleted folder is still present, the report lists each deleted file, and the scratch folder is created after the deletion. The same holds for the Stripped_Worktree of a real repository built from that tree.

**Validates: Requirements 5.6, 5.8, 5.9, 5.10**

### Property 6: The test-path rule is pure, case-blind and slash-blind, and sources are never tests

*For any* path, `is_test_path` gives the same answer for the path with each `\` replaced by `/`, with its letters in any case, and with leading, doubled or trailing separators on the components. *For any* path with a directory component in the Req 5.2 list or under `.kiro/red-rabbit/`, and *for any* file whose stem starts with `test_` or `test-`, ends with `_test` or `-test`, or equals `test`, `tests` or `conftest`, the answer is true. *For any* path, `is_source_path(path)` implies `is_test_path(path)` is false.

**Validates: Requirements 5.1, 5.2, 5.3, 5.4, 8.1, 8.2**

### Property 7: A rabbit's quote is a substring of its criterion

*For any* Promise text and any quote string, `check_quote` accepts the quote only when it is single-line and, with every backtick and asterisk deleted and whitespace collapsed on both sides, it has at least 3 words (or as many words as the Criterion_Body when that has fewer) and is a substring of one line of the Criterion_Body. The generators draw positive quotes with and without backticks, and negative quotes that overlap the marker or the title, hold fewer than 3 words or span two lines. *For any* accepted quote, the span that `check_quote` returns is a substring of the Promise text, and *for any* planter run, every rabbit entry of the Planter_Record holds a `quote` that is a substring of the Promise text of the entry it sits in, and a candidate whose quote is not found is refused with `quote not found in the criterion`.

**Validates: Requirements 9.11, 9.12, 9.18, 12.8**

### Property 8: The written manifest loads with the slice loader unchanged

*For any* non-empty set of rabbits (any Promise_Ids of the spec, any `bug_shape`, any single-line situation of up to 200 characters), the folder written by `write_out_folder` loads through `manifest.load_rabbits` with no error and with no change to `manifest.py`. Each loaded rabbit has the Rabbit_Id, the Promise_Id and the diff text of its source, each manifest entry has exactly the keys `diff`, `criterion` and `description`, each description is `<bug_shape>: <situation>` cut at 300 characters with no CR and no LF, and the entries are ordered by Promise_Position then by candidate rank.

**Validates: Requirements 11.1, 11.2, 11.6**

### Property 9: A diff is written byte for byte

*For any* diff text that is valid UTF-8, including text with CRLF, lone CR, lone LF, tabs and non-ASCII characters, the file `write_diff` produces holds exactly `text.encode("utf-8")`, with no byte order mark and no newline translation, and `manifest.load_rabbits` reads back the same text.

**Validates: Requirements 11.3, 11.4**

### Property 10: Rabbit_Ids match the pattern and do not collide

*For any* Promise_Position from 1 to 999, any Promise_Id string (including empty, non-ASCII, whitespace and 300 characters long) and any rank `k` from 1 to 999, `rabbit_id` returns `p<position>-<sanitized>-r<k>` that matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` and that holds only the characters `A-Za-z0-9._-`. *For any* two different pairs `(position, k)`, the two ids differ whatever the Promise_Ids are.

**Validates: Requirements 9.8, 11.2, 11.3**

### Property 11: The claim parser is total and fails closed

*For any* byte string, `parse_claims` returns without raising. Every claim it returns has a `candidate` that matches `candidate-<n>`, a `bug_shape` that is one of the 16 names, a non-empty single-line `situation` of at most 200 characters, a string `quote`, and, when the shape is `other`, a non-empty single-line `shape_reason` (in mode `control` only `candidate` and `situation` are required). *For any* input that is not UTF-8, not JSON, not an object with a `claims` list, or whose claim lacks a field or has a field of the wrong type or an unknown shape, that claim (or all of them) is reported as a fault by name and never returned as valid. *For any* generated set of slots (seeded, edited, created, unchanged, over the cap) and claims, `build_candidates` refuses with the stage `slot` exactly a slot above `--per-promise` (`over the per-promise cap`), a slot that holds a file outside the Source_Rule copies (`creates a file: <path>`), a changed slot with no claim and a claim on an unchanged slot, and the first `--per-promise` slots by number are the only ones that stay candidates.

**Validates: Requirements 9.8, 9.9, 9.10, 9.16**

### Property 12: The headcount counts back

*For any* mix of candidates and controls whose patches apply or fail to apply in any number of worktrees (the generators include hand-made no-op and inverted diff texts), the Headcount_Record satisfies `len(rabbit ids) - len(skipped_rabbit_ids ∩ rabbit ids) == planted_count`, every id in `skipped_rabbit_ids` is also in `plant_errors` (the record is built without `drillcmd.skipped_ids`, which would leave them out), no candidate refused before a worktree was created (slot, claim, quote, diff check, `history` or `duplicate`) is listed, and after a run on real temporary repositories `run_headcount` passes, leaves no worktree and leaves the live list empty. *For any* diff that `run_headcount` would flag as present in the repository history, `history.find` flags it before any worktree exists.

**Validates: Requirements 3.3, 3.7, 3.8, 3.9, 8.12**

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

*For any* exit code, stdout and stderr, `launch_failure` returns without raising. A non-zero exit code with empty stdout always gives a failure that quotes a line of at most 300 characters and the exit code. A zero exit code with non-empty stdout never gives a failure. *For any* session whose launch failed, and *for any* session that ran, lacks a requested file and shows a platform refusal in its output (a `red-rabbit:` line, a recorded denial line or a write-tool line with `status: Failed`, the stand-in mode `write-denied` being one generator branch), the planter answers DID_NOT_RUN, quotes the matching line cut at 300 characters, uses none of the output, and the promise is NOT TESTED with `no witness` (witness stage) or `did not run` (planter stage), never `witness invalid` and never `no rabbit bred`.

**Validates: Requirements 4.3, 4.4, 4.11**

### Property 17: Credit figures parse, and a reading never stops the run

*For any* named credit figures (any names, any used and total amounts with thousands commas, any ANSI colour around them) rendered as `<name>: <used>/<total> credits used` lines and a `Credits (<used> of <total> covered in plan)` line, `parse_credits` returns each figure under its name, and the `Credits (` line under the name `plan`; the driver's text (`Credits (32.50 of 50 covered in plan)` next to `kiroween2026: 0.00/4000 credits used`) is one pinned example. *For any* text without those shapes, including prose, empty text and arbitrary bytes decoded with replacement, it returns the empty mapping and does not raise. *For any* pair of readings, `credits_used` returns, for each name that both hold, `after - before`, and their sum when no name is missing from either reading and no difference is negative, and `None` as the sum otherwise.

**Validates: Requirements 14.2, 14.3, 14.4**

### Property 18: A witness is valid only when it is stable on the base commit

*For any* sequence of witness runs, `judge_validity` returns valid only when there are exactly three runs and each ends with exit code 0, executes at least one test, executes every selected test, and has no skipped, deselected or expected-failure test and no timeout. *For any* witness source and any set of failing test ids that name top-level test functions or methods of top-level `Test` classes, `prune_witness` deletes exactly the named nodes (with their decorators, and an emptied class), keeps every other byte of the source, and returns a source that still parses, and *for any* id that names no such node, or when no test is left, it reports a fault. *For any* byte string, `check_witness_source` returns no fault only when it is UTF-8, at most 65,536 bytes, parses, and holds a top-level `test_` function or `Test` class, and `check_card` returns situations only for UTF-8 JSON with 1 to 30 single-line strings of at most 200 characters.

**Validates: Requirements 6.5, 6.9, 7.1, 7.3, 7.4, 7.8, 7.9, 7.10, 7.11**

### Property 19: Input checks accept exactly the allowed values

*For any* text, the `--per-promise` check accepts it exactly when it is the decimal form of an integer from 1 to 10. *For any* number of selected promises N and any `--controls` setting, the plan estimate is `2N` sessions plus 2 when controls are set. *For any* `--kiro-cli` value list, the check refuses an empty list and any empty argument and names `--kiro-cli`.

**Validates: Requirements 1.6, 1.8, 2.3**

### Property 20: Prompts carry the promise and never the tests

*For any* Promise (any id, any multi-line text), spec folder, spec file names and source paths, the witness, planter and control prompts contain the Promise_Id, the verbatim text and the spec folder, end with the closing `AGENT:` instruction, and contain no witness text and no path from the Test_Path_Rule. The planter prompt lists all 16 shape names, names the path of the card file when the promise has one, and contains no card text, no witness text and no witness path (the card travels only as the file `card.json`). *For any* two different promises, the witness prompt of the first does not contain the text of the second.

**Validates: Requirements 4.9, 6.2, 6.3, 9.2, 9.4, 9.7**

### Property 21: A computed diff reproduces the edit

*For any* base file (with LF line endings, with CRLF line endings, or with no final newline) and any edit of it, `compute_diff` of the base bytes and the normalised edit gives a diff that `git apply` accepts on the base and that, applied, gives exactly the normalised edit; and *for any* edit equal to its base after normalisation the result is `no change`.

**Validates: Requirements 9.17**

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
| The own witness does not fail (exit 0, 2 to 5, timeout) | Refused with `own witness did not meet the failure checks` and the exit code. |
| Another witness fails | Collateral. The diff goes to `rejected/`, the tripped witnesses are in the record. |
| `ContainError` or a timeout in a proof run | The candidate gets `did not run` for that check. It is not written and is counted as not judged. |
| A worktree removal fails | The live entry stays (the drill's own rule). The pipeline starts no further session. The remaining stages are `did not run`. The final cleanup attempts every other path. The headcount fails, the record is written, nothing else is, exit 1. |
| `HeadcountError` | The record is written with the figures and the message, nothing else is written, each error and the record path are printed, exit 1. |
| A usage reading fails | The reading is `null` with a reason. The run continues. |
| The Out_Folder cannot be created or written | A message, exit 1. Earlier files stay; `rabbits.json` is last, so a folder that lacks it is refused by the drill. |
| An unexpected exception | Worktrees are cleaned up, the record is written with `run.status` `crashed` when possible, the error is printed, exit 1. `KeyboardInterrupt` and `SystemExit` clean up and are re-raised. |

Limits the design accepts, each stated in the README:

- A witness is written without a shell, so the agent cannot run it. Some witnesses will be invalid. The record says which and why.
- The hook that denies reads outside the worktree is fail-closed, but Kiro treats a hook that cannot start at all as no block. The preflight, the heartbeat and the `git status` check cover the cases they can; the residual is named in `isolation_notes`.
- The `/usage` command is the one the driver scripts already run (`kiro-step.sh:11`, `stage2.sh:23`). The Driver runs it once by hand before the canary and keeps its unfiltered output. If it gives no figure, the reading is `null` and the credits used are unknown.
- Output excerpts in the record can hold local paths. The Driver reads the record before committing it. No redaction is added, because agent output holds no environment values (the agent has no shell).
- Hypothesis cannot test that Kiro itself obeys the hook. That is the Driver's check in the acceptance run: the Planter_Record lists the deleted paths and the sessions' reasons.

## Testing Strategy

### Approach

The suite has two halves that complement each other. Example tests fix behaviour that does not vary with input: wiring, fixed text, layouts, each stand-in mode, each named fault. Hypothesis property tests (Hypothesis 6.150.0, pinned in `requirements-dev.txt`, no other library) cover the 21 properties above. Nothing is implemented from scratch that Hypothesis provides.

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
| `witness-valid` | writes a card and a stable passing witness, one test per card situation | witness valid, three green runs | pipeline example |
| `witness-fails-base` | writes a witness that fails on the clean code | NOT TESTED, `witness invalid` | example (listed) |
| `witness-one-bad-test` | writes a witness with one wrong assertion among good tests | the failing test is pruned, three fresh runs are green, the record lists the pruned id and the original file | example, Property 18 |
| `witness-all-bad` | every test of the witness fails | `no test left after pruning`, NOT TESTED, `witness invalid` | example |
| `witness-flaky` | writes a witness that passes once and fails once (counter file in temp, outside the worktree) | NOT TESTED, `witness invalid` | example |
| `witness-skip`, `witness-xfail`, `witness-xpass`, `witness-unparsable`, `witness-empty-file` | skip marker, expected failure, unexpected pass, syntax error, no test function | `witness invalid` with the named check (a skip or an expected failure is never a green test) | example, Property 18 |
| `witness-imports-tests` | writes a witness that imports a test module of the repository | `witness invalid` (the import fails in the stripped tree) | example |
| `card-missing`, `card-invalid` | writes a valid witness and no card, or a card that breaks Req 6.9 | the witness stays valid and the planter session gets no card | example |
| `no-file` | writes nothing | NOT TESTED, `no witness` | example |
| `write-denied` | the session asks the hook to write outside its scratch folder, the hook refuses, the stand-in exits 0 with `[tool] status: Failed: Write File` on stderr and writes no file | DID_NOT_RUN quoting the matching line, never `no witness` read as a model decision | example, Property 16 generator branch |
| `edit-creates-test-file` | creates a test file in its slot | slot refusal `creates a file: <path> (test file)`, files in `rejected/<id>/` | example (listed) |
| `edit-creates-kiro-file`, `edit-creates-config-file`, `edit-creates-file` | creates a `.kiro/` file, a configuration file or any other new file in its slot | slot refusal `creates a file: <path>` | example |
| `edit-no-change` | claims a slot that it left as seeded | `no change` | example, Property 11 |
| `edit-crlf-overwrite` | overwrites a CRLF source file with LF text | the edit is normalised to CRLF and the diff is the narrow change | example, Property 21 |
| `seed-too-large` | the repository holds more than 4 MB of source, so nothing is seeded, and the stand-in creates the changed file as one whole-file write | the prompt asks for whole-file writes and the candidate is still computed | example |
| `edit-history-revert` | an edit that restores an older committed version of the lines | refused with the stage `history`, absent from the Headcount_Record, the run still passes the headcount | example, Property 12 |
| `edit-narrow-valid` | a narrow bug in one slot that breaks its own witness only | Rabbit | pipeline example |
| `edit-own-witness-passes` | an edit that changes nothing observable | refused, `own witness did not meet the failure checks` | example |
| `edit-collateral` | a bug that also breaks another promise's witness | Collateral, in `rejected/`, absent from `rabbits.json` | example (listed) |
| `claim-bad-quote` | quote not in the criterion | refused, `quote not found in the criterion` | example (listed) |
| `claim-unknown-shape`, `claim-other-no-reason` | bad claim fields | that candidate refused, fault named | example, Property 11 |
| `claim-too-many` | more slots than `--per-promise` | the extra slots refused, `over the per-promise cap` | example, Property 11 |
| `no-agent-line` | no closing line | DID_NOT_RUN | example |
| `no-hook` | does not call the hook | DID_NOT_RUN, `the Kiro hook never fired` | example |
| `launch-fail` | exit 1, `Error: agent not found` on stderr, no stdout | DID_NOT_RUN quoting the line and the exit code, counted as started | example, Property 16 |
| `timeout` | sleeps (with `Limits(session=3)`) | DID_NOT_RUN `timed out after 3s`, process tree stopped | example |
| `write-outside` | writes `<cwd>/<source file>` directly | DID_NOT_RUN naming the path (`git status` differs) | example |
| `read-outside` | calls the hook with a `read_file` path of the `~` form and with an absolute path outside the worktree | hook exit 2 for both, recorded in the log | example |
| `detached-child` | starts a detached child process that outlives the session | the escape is recorded for the session, no further session starts, later stages read `did not run` | example |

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

Further example tests for Engine edits: `AgentRun.launched` for ran, timeout, no heartbeat and a refused preflight; `kirohook.build_command` with and without a read root (existing forms byte-identical, new form has the flag literal); `_guard.kiro_main` with `--read-root` (an existing path inside the root 0; `~/x`, `~user/x`, `$HOME/x`, `%USERPROFILE%/x`, a path with a leading space, a missing path inside the root and an absolute path outside the root all 2; a relative path joined to an absolute `cwd`; a relative path with no absolute `cwd` 2; no string `path` 2; no flag unchanged) (Req 4.12, 16.11); `procguard.exclusive_run` is the old context manager; `drill.live_worktree is drill._live_worktree`; `records` with and without `not_tested`; golden map files of `test_slice_golden.py` unchanged; `outfiles.write_bytes_file` leaves no temp file; `write_text_file` still refuses CR.

Further examples from Requirement 16.12 and the review brief: a witness that imports a test module of the repository is invalid (stand-in `witness-imports-tests`); the drill on a Rabbit_Folder whose `rabbits.json` is `{"rabbits": []}` exits 2 (`manifest.py:111-113`, Req 11.9; Property 8 covers runs with at least one Rabbit); a hook file of the repository is absent from a Stripped_Worktree (a marker hook that writes a file when it fires, Req 5.12); a `planter-record.json` whose `requirements_sha256` differs makes the drill exit 2 with both hashes named, and one with another `base_commit` prints a notice and continues (Req 15.9, 15.10); `contained=True` runs the stand-in through `procguard.run_contained` and the `detached-child` mode leaves an escape in the record; the clean-control arms count `<skipped>` elements from the junit file, a witness with an expected failure, an unexpected pass or a skip is not a green witness, and the pinned `pytest.ini` holds `xfail_strict = true` (Req 7.12); `is_source_path` refuses `DOCS/conf.py`, `Setup.py`, `.GitHub/x.py` and `.KIRO/x.py`, and the Property 2 and 6 generators mix upper and lower case (Req 16.15); the Engine pins of the private names listed under "Engine edits" (including `replay._patch_id` and `parser._CRITERION_RE`).

The full suite is run by the Driver before the canary (Req 17.13). Inside a Kiro session the suite is run without `test_containment_bypass.py`, `test_replay.py` and `test_properties.py` (`stage2.sh:11` bars them there), so a checkpoint inside a session runs `test_plant_*.py` plus the Engine test files that the task touched.

Other example tests: the plan text (Req 2.2, 2.3); the check order of Req 2.7 with two faults; `--promise` repeated and unknown; the Out_Folder inside the Repo through a symbolic link; the promise table; the controls notice of the drill and the folder `controls/` loading with `load_rabbits`; `planter-record.json` next to `rabbits.json` giving NOT TESTED rows in the drill, an invalid file giving exit 2, and no file giving the old behaviour; the README of the planter holds the controls paragraph; a scan that every Hypothesis test that calls git or pytest has `max_examples=10`; the static prompt corpus test (Req 9.6, 16.9) over every criterion under `.kiro/specs/` and every description in `apps/line/acceptance-sample-b/rabbits.json`.

### Acceptance run, kept apart from the suite

The suite and the acceptance run share no code path that starts the real `kiro-cli`.

- **The suite** never names the sample B repository. `test_plant_separation.py` builds its search string as `"red-rabbit-" + "sample-b"`, so that the file does not hold the literal itself, skips its own file, scans every other test file for that string and for a `plant` call with a `--kiro-cli` value that is not a stand-in, and fails on either. The `no_real_kiro` fixture removes `kiro-cli` from `PATH`.
- **The run** is a manual procedure of the Driver, written in `apps/line/acceptance-planter-sample-b/README.md` before the run and filled in after it: the two commands of Req 17.2 (`plant ... --confirm-credits --controls`, then `drill ... --reviewer-agent .kiro/agents/rr-reviewer.json`), the date, the counts and the credits used. Both output folders go into that acceptance folder. Before the run the Driver runs the full test suite and one manual `kiro-cli chat --no-interactive --trust-workspace /usage` (the command of Req 14.2, with `<prefix>` as the `--kiro-cli` value), and keeps the unfiltered output of that command in the acceptance README (Req 17.13). Then the Driver runs the canary and, only after it passed, the acceptance run, which is the last task of the spec.
- **The canary** (Req 17.10 to 17.12) is the Driver's command `python -m redrabbit plant --repo <sample B> --spec .kiro/specs/retry-backoff --out <new empty folder under the system temp directory> --promise AC-1 --per-promise 1 --confirm-credits`, which starts 2 sessions. It passes only when the Planter_Record shows both sessions `ran` with no refusal line and no changed-path reason, `witnesses/` holds `card_w1.json` and `test_w1.py` (at its top level, in `original/` or in `invalid/`), and the record holds at least one Candidate with a computed diff. It exists because kiro-cli exits 0 when a tool is denied, so a renamed or unapproved write tool would otherwise turn every promise into `no witness` or `no rabbit bred` without any error. The probe settled the tool names and the approval of `fs_write` on 3.5.0 (22 Nov 2026), and the canary checks that the whole path (card, witness, slots, computed diff) works on the real project at a cost of 2 sessions. A canary that fails stops the work before the acceptance run.
- **The check** is `check_acceptance.py`, a plain script (its name does not match `test_*.py`, so no pytest run collects it). It reads the two output folders and the Requirements_File and prints each finding of Req 17.3 to 17.5: at least 6 rabbits with distinct patch ids (it counts `replay._patch_id` values, not entries), at least 2 rabbits with ESCAPED from `examples`, at least 1 with ESCAPED from `full`, every quote a substring of its promise text, the `.kiro/red-rabbit/` paths among the deleted ones, and both exit codes. Its logic is a pure function `findings(planter_record, drill_record, requirements_text)` with canned-record tests in `apps/line/tests/test_check_acceptance.py`. Those tests run no `kiro-cli` and open no real output.
- **The sign-off** is `signoff.md`, written by the maintainer after the run: one line per escaped rabbit (`real bug`, `equivalent mutant` or `wrong clause`, a date and a name). The README claims a hole only for a `real bug` line and lists every other escape as `unsigned` or with its result. `check_acceptance.py` reports an escape with no sign-off line as `unsigned`.
- **Tasks.** `tasks.md` marks the acceptance run as a Driver task and the sign-off as a maintainer task. No sub-agent task starts either.
