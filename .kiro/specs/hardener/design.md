# Design Document

## Overview

The hardener adds one subcommand, `python -m redrabbit harden`. It reads a finished drill (`drill-record.json`), picks the holes (promises whose rabbits escaped every gate that ran), and for each hole it runs one Kiro agent, the hardener, in a stripped throwaway worktree. The agent may add new test files under the project's tests folder and nothing else. It never sees a witness, a rabbit diff, a claim, a situation or a planter file. Red Rabbit then proves the result with four proofs (base green three times, the escaped rabbit now caught, a fresh rabbit bred by the planter caught, no earlier catch lost). A promise is CLOSED only when all four pass. The user applies the proposed diff by hand. Nothing in the Repo is written.

Every proof runs agent-authored Python, so every Gate_Run that executes a New_Test_File runs inside a **proof isolation boundary** (Requirement 22): a read-only exported copy of the tree with no `.git`, a scratch-only writable area, and an operating-system sandbox (Landlock on Linux, an AppContainer on Windows 11). If the boundary is denied, unavailable or compromised the proof is `did not run`, never `passed`, and the promise is NOT CLOSED. Every Hole of the input record appears exactly once in the record; a Hole that `--promise` did not select is `NOT RUN`.

Almost everything exists. The hardener adds orchestration, one pure hole selector, one pure Attempt_Check (paths, shape, forbidden constructs, library rule), pure proof judges, a pure state function, a record codec, a forbidden-material strip with a leak scan, a session runner, the proof-isolation modules, and one adapter (`planterbridge.py`) that is the only file that touches the planter's stage functions. New code lives in `skeleton/redrabbit/hardener/`. Two Engine files get an edit (`__main__.py` and `gate.py`, see "Engine-file change table").

### Design decisions (the requirements decide the rest)

The requirements are normative. This table holds only the choices that the requirements leave to the design, and the reading of the few places where two requirements meet.

| # | Point | Decision | Reason |
|---|---|---|---|
| H1 | Off_Limits_Files and Engine edits (Req 18.3, 18.6, 22.10) | Two fixed tables below. The Engine-file change table has **two rows**: `skeleton/redrabbit/__main__.py` (registers `harden`) and `skeleton/redrabbit/gate.py` (an optional `isolation` argument for `SeededPytestGate` and the executed test ids in `detail`). `procguard.py` and `gateenv.py` are **not** changed (see H11). | `replay.py` is edited by the planter, so `harden` cannot be registered there. `__main__._dispatch` already routes `live` and `containment` and is edited by neither other lane. `gate.py` is edited by neither other lane (it is not in the Off_Limits table). The isolation has to change the pytest command, its environment and the place of the junit file, and only `gate.py` builds those. A hardener-side copy of the gate would duplicate it, which Req 18.1 forbids. |
| H2 | Requirement 5.8 attempt check versus status comparison | **Implement 5.8 as the requirements word it, split by who can see the change.** `session.py` answers DID_NOT_RUN only for the before-status that is not empty and for a changed `HEAD` or index file of the worktree's git directory. Every entry of the after-status goes to the Attempt_Check, so a source write is the failure `attempt check` and never a launch fault. See "The 5.8 split". | `git status` never shows a change inside `.git`, and every status entry outside the Tests_Path is a decision of the model, not a platform fault. Making it DID_NOT_RUN would hide a real "the model tried to write source" as a launch problem, which Req 5.4 forbids. |
| H3 | `--apply` | **No option.** The printed `git -C <Repo> apply <diff>` line is the step. | Req 17.3. The demo proof is the machine-proved CLOSED plus the computed diff plus the fresh rabbit caught. Applying a test to a user's repository is the user's decision, and an apply path would need its own containment and rollback story. |
| H4 | Promise map cell state | **No new state.** No renderer, no `records.py` field, no drill record write. | Req 17.2. A map cell is derived from rabbit answers. A closed hole has no rabbit answer of its own. After the user applies the diff, a new `drill` shows the escaped rabbit CAUGHT, which is the map's own proof. |
| H5 | Requirement 11.3 (exact condition) and 11.7 (every added test executes) | **11.3 as worded.** For the `full` arm every Gate_Run's `tests_executed` is greater than the stripped baseline of the same arm and seed (H6). For the `examples` arm it is greater than that stripped baseline when the Attempt holds at least one test function or method with no `@given` decorator, and at least equal to it otherwise (the `examples` arm runs `-m "not hypothesis"`, so a Hypothesis-only test does not raise its count). Decided by AST in `attempt.py` (`arm_floor`). **11.7 as worded.** `attempt.added_test_ids` lists every test function and method that the Attempt added. The **source of the executed ids** is a new `detail["executed_test_ids"]` that `gate.py` fills from the junit file (H13). For each round (seed), the union of the executed ids of the two arms must hold every added id, else the Base_Proof is `failed` with `test not executed: <id>`. When the ids are not available (key missing, junit unreadable, or `len(ids) != tests_executed`), the Base_Proof is `did not run` with the reason `executed test ids not available`, because a missing observation is not a result. | Without the `@given` rule a property-style test could never close a hole, although the prompt asks for "example test or property". The ids come from the same junit file that gives `tests_executed`, so the count and the ids cannot disagree silently. |
| H6 | Requirement 11.3 baseline source | **The baseline is measured by the hardener and is never taken from the Drill_Record.** At the start of the Base_Proof of each Selected_Hole, before the Proposed_Diff is applied to any worktree, the hardener runs each arm (`examples`, `full`) at each seed (0, 1, 2) once on the stripped, unpatched Base_Commit tree, in the same proof isolation boundary (6 Gate_Runs, role `base`, `required` true, not cached across holes). The executed count of a run is the baseline for the same arm and seed. The six answers (arm, seed, verdict, exit code, executed count) are stored under `proofs.base.baseline_runs` (Req 16.4). The Base_Proof requires the arm floor of H5 for each of its six runs against the baseline of the same arm and seed. If a baseline run is not `ESCAPED`, or its executed count or isolation result is not available, the Base_Proof is `did not run` with the reason `baseline not green under the proof boundary: <verdict>` (or `baseline not available`), and no Proposed_Diff run starts. The `baseline_answers` of the Drill_Record are not read for this comparison, and the record holds no `source` key. | A proof tree is stripped of Forbidden_Material (Req 22.8) and can collect fewer tests than the unstripped tree that the drill ran, so only a baseline taken on the same stripped tree compares like with like (Req 11.3). The executed count of the stripped tree for the same arm and seed is the number that a new test must exceed. |
| H7 | Requirement 4.9 "every Fresh_Rabbit" | The Headcount_Record lists **every candidate whose patch was tried in a worktree**, planted or rejected, not only the accepted Fresh_Rabbits. `planted_count` counts those whose patch applied. Each one whose patch did not apply is in `plant_errors` and in `skipped_rabbit_ids`, and is named in the Harden_Record (H8). | The planter's proof planted rejected candidates too. `planted_count` counts them, and the headcount compares it with the listed ids. Listing only Fresh_Rabbits makes the count mismatch. |
| H8 | Unique fresh ids (Req 4.9, 13.12) | Every fresh candidate whose patch was tried gets the unique id `fresh-p<position>-<sanitized id>-r<k>` (for example `fresh-p1-AC-1-r1`), unique across the run and never equal to an id of the Drill_Record (if `k` would collide the bridge appends `-<n>` until it is free). `proofs.fresh.not_applied` in the Harden_Record names each candidate whose patch did not apply, with the git message. | The planter numbers `p<position>-<id>-r<k>` again, and the Drill_Record already holds `p1-AC-1-r1`. One merged record needs unique ids (Req 4.9), and Req 13.12 asks that the failures are named. |
| H9 | Requirement 10.4 apply check | Done in a **dedicated live worktree** (role `apply-check`) that applies the Proposed_Diff through `drill.live_worktree(..., patch=diff)`. The worktree is stripped and leak-scanned like every Proof_Worktree (Req 22.8), is on the live list and in the ledger (so the headcount sees it), runs **no test**, and has `required` false and `proof_isolation.result` `not required`. The bytes of every applied file are then compared with the Attempt bytes. A refusal of the diff or a differing byte is NOT CLOSED with the failing proof `attempt check` and the git message or the first differing path. | `live_worktree` applies with `git apply`, so a refusal is the same refusal. The byte compare adds a line-ending check at the same cost. The strip applies here because Req 22.8 lists the apply-check worktree. |
| H10 | Exit code when the run was stopped | `stopped` set (escaped process, removal failure, repository files changed) gives exit 1. Requirement 4.13 (exit 0) holds for a run that completed. | A stopped run did not finish its holes. |
| H11 | Proof isolation mechanism (Req 22.2) | An **exported tree** (no `.git`, forbidden material stripped, read-only by the sandbox) plus an **operating-system sandbox**: Landlock through `ctypes` on Linux, an AppContainer through `ctypes` and `icacls` on Windows 11. The sandbox is applied by a small launcher script that the gate starts in place of `python -m pytest`, so `procguard.run_contained` (Job Object, process snapshot) runs unchanged around it. See "Proof isolation". | The standard library and `pytest` are the only dependencies, no administrator or root right is needed, and a launcher keeps `procguard.py` and `gateenv.py` unchanged. An audit hook or an AST denylist is not isolation (Req 22.7). |
| H12 | Unselected holes (Req 2.11, 15.5, 15.6) | `holes.partition(selection, promise_ids)` returns `(selected, unselected)`. The state function takes only selected holes. `pipeline.assemble_promises` builds one entry per Hole: a processed entry for a selected hole, and `unselected_entry(hole)` (state `NOT RUN`, reason `not selected`, no failing proof, session `not started`, four proofs `did not run` with reason `not selected`, no diff, empty `isolation.worktrees`) for an unselected one. | A single list in position order keeps the table, the record and the apply lines derived from one source. |
| H13 | Source of executed test ids and of `tests_executed` | `gate.py` adds `detail["executed_test_ids"]` and `detail["selected_test_ids"]` **only when an isolation is passed**. With no isolation `detail` is byte-identical to today, so the drill record writer and `records.py` see no new key. | The drill record codec lists the detail keys it keeps. Extra keys only inside the hardener's in-memory answers cannot reach it. |
| H14 | Reading of Req 15.1, 15.3, 16.7 and 16.11 on "every worktree" | Each worktree object of the `isolation` record carries a **top-level boolean `required`** (a sibling of `role`, `path` and `proof_isolation`, not a key inside `proof_isolation`). `required` is `true` for a worktree in which a test runs (every `base`, `escape`, `fresh` and `collateral` worktree, the baseline worktrees of H6 included) and `false` for the `agent` and `apply-check` worktrees, which run no test. A promise is CLOSED, and a record is valid as CLOSED, only if the four proofs are `passed` and **every worktree with `required` true has `proof_isolation.result` `enforced`**. The state function takes the list of `(role, required, result)` triples of the promise and applies that rule. A worktree with `required` false must hold the result `not required`. The loader adds, as a soundness rule, that a CLOSED promise holds at least one required worktree for each of `base`, `escape`, `fresh` and `collateral`, each with `self_test` `passed`, a clean `leak_scan` and `canary_result` `unchanged`. | Taken literally, "any worktree has a result other than `enforced`" would reject every CLOSED record, because the agent and the apply-check worktrees run no test. A top-level `required` lets the loader and the state function read the flag without opening `proof_isolation`. |

### Research summary

| Finding | Source | Consequence |
|---|---|---|
| `guarded_run` calls `_check_clean_tree` for the agent named `red-rabbit-hardener`: `git status --porcelain` empty and `HEAD^{tree}` equal to the base tree. | `agents.py` (`_check_clean_tree`, `guarded_run`) | The strip must leave `git status` empty. |
| **Probe, git, this machine, 2026:** in a linked worktree, after `rmtree .kiro/red-rabbit` and `unlink drill-record.json`, `git status --porcelain` listed ` D` for each. After `git update-index --skip-worktree -- <those paths>` the status was empty and the real `agents._check_clean_tree(worktree, base)` returned without error. A new `tests/test_new.py` then showed as `?? tests/test_new.py` and a **recreated hidden file did not show at all**. `git add --intent-to-add` plus `git diff <base> -- tests` gave a clean `new file mode 100644` diff. `git worktree remove --force` succeeded and the main repository stayed clean (the index of a linked worktree is its own). | The skip-worktree way works with `agents.py` unchanged (confirms Req 6.4). It has one blind spot: a recreated hidden path. `session.py` closes it by testing every hidden path with `os.path.lexists` after the session. |
| `agents.guarded_run` in this tree has no `read_root`, no `contained`, `AgentRun` has no `launched`, `drill` only has `_live_worktree`, `procguard` only `_exclusive_run` and `take_escapes`, there is no `launchfail.py`, no `planter/` package. All of these are added by the planter lane. | `agents.py`, `drill.py`, `procguard.py`, `skeleton/redrabbit/` listing | The capability check (Req 4.1) refuses a live run today. Pure modules and the capability refusal are testable now. Tests that start a Hardener_Session skip with a named reason until the planter is merged (see "Testing Strategy"). |
| `gate.SeededPytestGate.run(worktree, arm, seed, timeout)` is the one pytest call. It returns a `GateAnswer` with `detail` keys `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids`. Exit 0 with executed > 0 is `ESCAPED`, exit 1 is `CAUGHT`, anything else `DID_NOT_RUN`. The `examples` arm adds `-m "not hypothesis"`. It starts `python -m pytest --collect-only` and then `python -m pytest --junitxml=<mkstemp in the system temp>` with `procguard.run_contained`, in the folder it is given, with the environment of `gateenv.build_gate_env`. **Both pytest processes import and run the test file**, so both must sit inside the boundary. The junit file and the gate scratch folder are created in the system temp, where a sandboxed process may not write. | `gate.py` (`verdict_for`, `SeededPytestGate.run`, `_read_junit`) | Gate_Runs call it inside a hardener-owned worktree. H5 follows from the marker. The isolation needs three hooks in `gate.py` (wrap the command, adjust the environment, place the junit file in the scratch), which is the second Engine row (H1). |
| Neither `procguard.py` nor `gateenv.py` restricts what a child reads or writes. `procguard` kills process trees (Job Object on Windows, process group and subreaper on Linux). `gateenv` disables git transports and credential prompts. | `procguard.py`, `gateenv.py` | They stay unchanged (H11). The sandbox is applied inside the child by a launcher, so the Job Object and the process snapshot still wrap the whole tree. |
| **Linux:** Landlock restricts file system access of the calling thread tree, needs no root, is applied with three syscalls (`landlock_create_ruleset`, `landlock_add_rule`, `landlock_restrict_self`) after `prctl(PR_SET_NO_NEW_PRIVS)`, and cannot be lifted by the process. An access right that the ruleset handles is denied everywhere except below the paths that the rules name. The truncate right exists from ABI 3 (kernel 6.2); scoped signals and abstract unix sockets from ABI 6; TCP from ABI 4. [Landlock user documentation](https://docs.kernel.org/userspace-api/landlock.html) (content rephrased for compliance with licensing restrictions). | kernel documentation | Linux mechanism of H11. ABI below 3 is `unavailable`, because a test could truncate a file it may not open for writing under a lower ABI. |
| **Windows:** an AppContainer process (`userenv.CreateAppContainerProfile`, `STARTUPINFOEX` with `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`) can access only objects whose ACL names its package SID or `ALL APPLICATION PACKAGES`, has no network without a capability, and needs no administrator right. Profile folders of the user carry no such entry. [AppContainer isolation](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation) (content rephrased for compliance with licensing restrictions). | Microsoft documentation | Windows mechanism of H11. Access to the exported tree, the scratch and the interpreter folders is granted with `icacls` to the per-run package SID and removed afterwards. |
| `drill._live_worktree(repo, base, entry_id, patch, ledger)` registers the live entry first, creates the worktree, applies one patch, and removes it and the entry on exit; a removal failure sets `handle.removal_error` and keeps the entry. `WorktreeManager.apply` runs plain `git apply` and raises `PatchApplyError`. | `drill.py`, `worktree.py` | The Proposed_Diff and a rabbit patch are joined into **one** patch text (`proposed + rabbit.patch`, each ending in a newline). The two touch disjoint files (a rabbit patch touches source files only), so one `git apply` is atomic. |
| `run_headcount` expects `planted_count == len(code rabbits) - len(skipped intersect code rabbits)`, checks leftover worktrees against `worktree_paths`, and reads the remote snapshot and repo file hash. `drillcmd.skipped_ids` keeps plant errors out of `skipped_rabbit_ids`; the headcount does not. | `headcount.py`, `drillcmd.py` | `headcountrec.py` builds the skipped list itself (as the planter does), never calls `drillcmd.skipped_ids`. |
| `inputs.resolve_repo` returns the repository top level and the **HEAD** commit. `inputs.read_requirements(repo, base_commit, spec)` returns `SpecInfo(spec_rel, sha256, criteria)` from the given commit. | `inputs.py` | The hardener uses `resolve_repo` for the top level only and the record's `base_commit` everywhere else. |
| `rendercmd.load_record(path)` raises `InputError` with the path in the message. `DrillRecord` has no `not_tested` field in this tree (the planter adds it). | `rendercmd.py`, `records.py` | `not_tested` is read from the raw JSON of the Record_File, as Req 2.1 says. |
| `python -m redrabbit --help` is produced by `replay.main`'s argparse. `__main__._dispatch` routes `live` and `containment` before it. | `__main__.py`, `replay.py` | `harden` is routed in `_dispatch`. `--help` needs a small additive block (see H1 and "Engine-file change table"). |
| The sample B drill record (`apps/line/acceptance-sample-b/promise-map.txt`) shows AC-1 escaping `examples` and `full` but caught by `reviewer`. | `apps/line/acceptance-sample-b/` | Under Req 2 that is not a hole. The Driver task needs a record whose hole escaped every gate that ran (a drill run with `--gates examples full`, no credits). |
| The planter design fixes the names `pipeline.stage_witness`, `stage_combined`, `stage_planter`, `usage.read_usage`, `usage.credits_used`, `rules.is_test_path`, `claims.sanitize_promise_id`, `plantrecord.loads`, but fixes the parameter lists of none of the three stage functions. | `.kiro/specs/planter/design.md` ("pipeline.py") | All stage calls sit in `planterbridge.py`. The bridge's first task reads the merged planter and pins each signature (Req 19.9). The rest of the hardener sees only the `FreshBreeder` protocol. |
| The wiring lane (`origin/lane-b`) lists the planter's files as its Off_Limits tuple and adds `mcpserver/`, power folders and edits `skeleton/pyproject.toml`, root `README.md`, `apps/guarddrill/*`. It never touches `__main__.py`. | `git show origin/lane-b:.kiro/specs/wiring/design.md` ("Off-limits files", "Edited files outside the new modules") | Off_Limits table below. |
| Hypothesis `@given` adds the `hypothesis` marker through its pytest plugin. | Hypothesis documentation (pytest plugin, `hypothesis` marker) | H5. |

### Size of a run

For H selected holes, E escaped rabbits per hole, F fresh rabbits per hole (`--fresh`), C re-run catches: sessions `2H` (one hardener, one planter breeding). Worktrees per hole: 1 session, 1 apply check, 6 base, 6 stripped-baseline, 2 per escaped rabbit, 2 per fresh rabbit, one per collateral re-run, plus the planter's own. Sample B at one hole: about 1 + 1 + 6 + 6 + 2 + 2 + 8 = 26 worktrees and 24 pytest runs, plus the planter's. Each Gate_Run adds one tree export (a file copy) and one boundary start. Credits: two sessions per hole and two usage readings. Everything runs one at a time because of the Turn.

## Architecture

```mermaid
flowchart TD
    M["__main__._dispatch: argv[0] == harden"] --> CLI["hardener.cli.run_harden"]
    CLI --> IN["inputs: args, record, base commit, spec, --promise, out folder"]
    IN -->|"fault"| X2["exit 2, nothing written"]
    IN --> NH{"any hole selected?"}
    NH -->|"no"| EMPTY["print: no holes, write empty record, exit 0"]
    NH -->|"yes"| TP["tests path from the base commit"]
    TP -->|"none"| X2
    TP --> GATE{"--confirm-credits?"}
    GATE -->|"no"| PLAN["print plan + refusal line, exit 2"]
    GATE -->|"yes"| CAP["capability check"]
    CAP -->|"missing"| X1["exit 1, nothing started"]
    CAP --> CT["containment.verify, remote and file snapshots"]
    CT -->|"ContainmentError"| X1
    CT --> U1["usage reading 1"]
    U1 --> LOOP["per Hole in promise order: selected, run_hole; unselected, NOT RUN entry (no work)"]
    LOOP --> U2["usage reading 2"]
    U2 --> CLEAN["remove every worktree, capture failures"]
    CLEAN --> HC["headcount on the merged ledger, repo file recheck"]
    HC -->|"fail"| REC1["record only, every hole NOT CLOSED, exit 1"]
    HC -->|"pass"| OUT["write diffs, then harden-record.json last"]
    OUT --> TAB["print table, git apply lines, final line, exit 0 (or 1 when stopped)"]
```

### One hole (`run_hole`)

```mermaid
flowchart TD
    S0["leak-checked prompt"] --> S1["Hardener_Worktree: live_worktree, delete forbidden material, skip-worktree, status empty, leak scan"]
    S1 -->|"leak or setup fault"| NC1["NOT CLOSED: hardener session"]
    S1 --> S2["session: guarded_run contained, read_root = worktree"]
    S2 -->|"DID_NOT_RUN"| NC1
    S2 --> S3["Attempt = git status after; hidden-path and git-admin check"]
    S3 --> S4{"Attempt_Check (paths, shape, constructs, imports)"}
    S4 -->|"refused or empty"| NC2["NOT CLOSED: attempt check, no proof, no diff file"]
    S4 --> S5["Proposed_Diff computed by git; worktree removed"]
    S5 --> S6["apply check: dedicated live worktree, strip + leak scan, apply diff, byte compare, no test"]
    S6 -->|"fails"| NC2
    S6 --> P1["Proof 1 base: 3 rounds x 2 arms, each Gate_Run in the Proof_Isolation"]
    P1 -->|"failed / did not run"| NC3["NOT CLOSED: base"]
    P1 --> P2["Proof 2 escape: per escaped rabbit, isolated"]
    P2 -->|"failed / did not run"| NC4["NOT CLOSED: escape"]
    P2 --> P3["Proof 3 fresh: fix diff sha, planter breeds, new tests catch it"]
    P3 --> P4{"fresh passed, or did not run for an unavailable reason or an isolation reason?"}
    P3 -->|"failed or did not run (error)"| NC5["NOT CLOSED: fresh"]
    P4 --> P5["Proof 4 collateral: re-run every earlier catch, isolated"]
    P5 --> ST["state function: CLOSED only if all four passed and every required Proof_Isolation is enforced"]
```

The scheduler is one pure function (`proofs.next_step`) so the order in the diagrams is a tested property (P14), not a convention. A Gate_Run that executes a New_Test_File is always the three steps `strip + leak scan` (Req 22.8), `export + boundary` (Req 22.1) and `canary check` (Req 22.6); see "Proof isolation".

## Module map (new modules only)

Package path: `skeleton/redrabbit/hardener/`. It never imports from `apps/`. Only `planterbridge.py` and `caps.py` import planter names, and only inside functions.

```
skeleton/redrabbit/hardener/
  __init__.py        # docstring only; imports nothing
  holes.py           # select_holes, is_escaped, partition, HoleSelection (pure)
  attempt.py         # Attempt, parse_status_z, check_attempt, new_test_file_path_ok, check_diff_paths, arm_floor, added_test_ids (pure)
  imports.py         # allowed_imports, scan_imports, find_forbidden_constructs (pure, ast)
  states.py          # ProofResult, HoleFacts, hole_state, next_step (pure)
  proofs.py          # judge_base, judge_escape, judge_fresh, judge_collateral, accept_fresh, with_isolation (pure); belongs_to_new_file (pure)
  prompt.py          # build_prompt, shared_substring_len, BANNED_WORDS (pure)
  forbidden.py       # forbidden_paths (pure), delete_forbidden, hide_deleted, leak_scan (file system + git update-index)
  session.py         # run_session: worktree, strip, guarded_run, Attempt reading, diff
  gateruns.py        # run_arm: live worktree, strip, export, boundary, SeededPytestGate(isolation=...); GateRunRecord
  isolation.py       # BoundaryPlan, plan_boundary, classify, IsolationFacts, Boundary protocol, OsBoundary (pure core + facade)
  isolation_linux.py   # Landlock probe and ruleset (ctypes); imported by the launcher and by OsBoundary on Linux only
  isolation_windows.py # AppContainer profile, icacls grants, CreateProcess with security capabilities (ctypes); Windows only
  isolate_launcher.py  # stand-alone script (stdlib only, imports nothing of redrabbit): applies the sandbox, then runs pytest
  proofarea.py       # ProofArea: run root, export_tree, scratch, private folder, canaries, tree digest, cleanup
  fresh.py           # FreshBreeder protocol, FreshRequest, FreshResult, unavailable(...) checks
  planterbridge.py   # the only adapter to planter stage functions and usage (imports at call time)
  caps.py            # capability check (inspect-based, imports nothing from the planter at module load)
  headcountrec.py    # merge_ledgers, build_headcount_record
  hardenrecord.py    # dataclasses, dumps, loads, load_file, validate (codec and loader)
  output.py          # write_out_folder, atomic_write_bytes, promise_folder_name
  pipeline.py        # run(plan, breeder, boundary, limits) -> HardenOutcome; assemble_promises
  cli.py             # argparse, prepare, plan_text, promise_table, run_harden
  README.md
skeleton/tests/
  _harden_standins.py  _harden_world.py
  test_harden_holes.py  test_harden_attempt.py  test_harden_imports.py  test_harden_states.py
  test_harden_proofs.py  test_harden_prompt.py  test_harden_forbidden.py  test_harden_session.py
  test_harden_gateruns.py  test_harden_fresh.py  test_harden_caps.py  test_harden_headcount.py
  test_harden_record.py  test_harden_output.py  test_harden_cli.py  test_harden_pipeline.py
  test_harden_isolation_plan.py  test_harden_proofarea.py  test_harden_isolation_malicious.py
  test_harden_isolation_failclosed.py  test_harden_hostile_reads.py  test_harden_unselected.py
  test_harden_scope.py  test_harden_pins.py  test_harden_properties.py
apps/line/acceptance-hardener-sample-b/        # created by the Driver's run (task list), not by tests
  README.md  check_acceptance.py  signoff.md  harden/
apps/line/tests/test_check_acceptance_hardener.py   # canned records only
```

## Components and Interfaces

### The CLI flow and exit codes (`cli.py`)

```python
DEFAULT_KIRO_CLI = ("kiro-cli",)
CREDITS_LINE = ("harden starts kiro-cli and costs credits. Nothing was started. "
                "Run it again with --confirm-credits to confirm.")
NO_HOLES_LINE = "no holes: nothing to harden"

def run_harden(argv: Sequence[str]) -> int            # parses argv itself; prog "redrabbit harden"
def prepare(args) -> HardenPlan                        # steps 1-7; creates nothing
def plan_text(plan: HardenPlan) -> str
def promise_table(record: HardenRecord) -> str
```

Steps, in the order of Req 1.15. A fault in step n is reported before step n+1 runs.

| Step | Check | Fault |
|---|---|---|
| 1 | `argparse`: `--repo --spec --record --out` required; `--confirm-credits`; `--promise` (`action="append"`); `--fresh` read as text; `--planter-out`; `--kiro-cli` (`nargs="*"`, default `None`). `--fresh` must be an integer 1 to 5 (default 1). `--kiro-cli` goes through `drillcmd.check_kiro_cli`. | exit 2, message names the value or `--kiro-cli` |
| 2 | Read the Record_File bytes once (sha256 for `record_sha256`), `rendercmd.load_record(path)`, then the raw JSON `not_tested` (must be an object of strings, else `InputError` naming the key). The bytes are hashed again after the load; a difference is an `InputError` (`changed while reading`). | exit 2, path and loader message |
| 3 | `inputs.resolve_repo(--repo)` for the top level. `git cat-file -e <base_commit>^{commit}` in the Repo. | exit 2, Base_Commit and Repo |
| 4 | `inputs.read_requirements(repo, record.base_commit, --spec)` (the Drill_Command's own function and messages). `SpecInfo.sha256` must equal `record.spec_hash`. | exit 2, both hashes |
| 5 | `--promise` duplicates; `holes.select_holes(...)`; each named id must be a Hole, else the message of Req 1.13 with the reason from `HoleSelection.status`. `holes.partition` then splits the Holes into Selected_Holes and Unselected_Holes (Req 2.11). | exit 2 |
| 6 | Out_Folder: exists non-empty or not a folder; resolved (with links) equals or lies inside the Repo; equals or lies inside the Planter_Out. Uses `os.path.realpath` and `guardscratch.path_within`. | exit 2 |
| 6b | No hole selected: print `NO_HOLES_LINE`, write an empty-promises Harden_Record (`tests_path` derived if possible, else `null`), start nothing, exit 0. | exit 0 |
| 7 | Tests_Path: top-level tree `tests`, else `test`, in the Base_Commit (`git ls-tree -d --name-only <base>`). | exit 2 naming both |
| 8 | No `--confirm-credits`: print `plan_text` and `CREDITS_LINE`; nothing created. | exit 2 |
| 9 | `caps.check()` | exit 1, each missing name and the sentence of Req 4.1 |
| 10 | `containment.verify(repo)` | exit 1, the error text |
| 11 | `pipeline.run(plan, breeder=planterbridge.PlanterBreeder(plan), boundary=isolation.OsBoundary())` | see below |

Exit codes: **0** the run completed (any mix of CLOSED and NOT CLOSED) or no holes; **1** capability missing, containment error, a removal failure, a headcount error, a changed repository, a stopped run (escaped process) or an unexpected error (the record is still written, with `stopped`); **2** every input fault and a missing `--confirm-credits`.

`plan_text` names the Repo, `base_commit[:12]`, the Spec_Folder, the Record_File, the Selected_Hole ids, the Tests_Path, `--fresh`, the Planter_Out, the `--kiro-cli` prefix, and `at most <2 x holes> Kiro sessions`, plus `2 Credit_Readings` as separate from the sessions.

`promise_table(record)` prints one line per Hole of the input record, in position order, from the Harden_Record only (Req 3.7, 15.4):

- a Selected_Hole that is CLOSED: `CLOSED (machine-proved, person sign-off pending)` (a presentation string; the stored `state` is `CLOSED`), then the diff path;
- a Selected_Hole that is NOT CLOSED: `NOT CLOSED`, the failing proof and the diff path when one exists;
- an Unselected_Hole: `NOT RUN  not selected`, no diff path.

The `git -C <Repo> apply <diff>` lines come from the entries with `selected` true and `state` CLOSED, and from no other entry. The last line counts CLOSED, NOT CLOSED, NOT RUN and the Kiro sessions started. `holes.partition` and the record, not the CLI, decide which line a Hole gets.

### Hole selection (`holes.py`)

```python
@dataclass(frozen=True)
class PromiseStatus:
    promise_id: str
    is_hole: bool
    reason: str            # "" for a hole, else "no rabbit" | "NOT TESTED" | "caught by <gate>" | "a gate did not run" | "not in the spec"

@dataclass(frozen=True)
class HoleInfo:
    promise: Promise
    position: int                         # 1-based
    escaped: tuple[CodeRabbit, ...]       # order of record.rabbits
    gate_did_not_run: tuple[str, ...]     # rabbit ids of this promise with a DID_NOT_RUN answer

@dataclass(frozen=True)
class HoleSelection:
    holes: tuple[HoleInfo, ...]           # promise-position order
    status: Mapping[str, PromiseStatus]   # every spec promise id and every record-only promise id

def is_escaped(record: DrillRecord, rabbit_id: str) -> bool
def select_holes(record: DrillRecord, not_tested_raw: Mapping[str, str],
                 promises: Sequence[Promise]) -> HoleSelection
def partition(selection: HoleSelection, named: Sequence[str]) -> tuple[tuple[HoleInfo, ...], tuple[HoleInfo, ...]]
    # (selected, unselected); named empty means every Hole is selected; both in position order;
    # every Hole is in exactly one of the two (Req 2.11)
```

Pure: no git, no file, no gate (Req 2.1). Rules per Code_Rabbit: collect every answer `(rabbit_id, gate, seed)` of the record. Escaped only when at least one answer exists and **all** are `ESCAPED`. A `DID_NOT_RUN` answer makes it not escaped and lists it under `gate_did_not_run`. A `CAUGHT` answer makes it not escaped. Guard rabbits are ignored. Status per promise, first rule wins: id not in the spec, `NOT TESTED` (a key of `not_tested_raw`), no Code_Rabbit, at least one escaped rabbit (a Hole), a rabbit with `DID_NOT_RUN` (`a gate did not run`), else `caught by <first gate with a CAUGHT answer in sorted gate name order>`. A promise with both an escaped rabbit and a caught rabbit is a Hole. Answers are read through `sorted` keys so the dict order never matters (Req 2.8).

### Hardener worktree preparation, strip and leak scan (`forbidden.py`)

```python
FORBIDDEN_FILE_NAMES = ("drill-record.json", "planter-record.json", "harden-record.json",
                        "rabbits.json", "promise-map.txt", "promise-map.html")
FORBIDDEN_SUFFIXES = (".diff",)
FORBIDDEN_DIR_NAMES = ("witnesses", "rejected", "controls")
FORBIDDEN_TREES = (".kiro/red-rabbit", ".kiro/hooks")
MIN_NEEDLE = 20

@dataclass(frozen=True)
class Material:                 # what the leak scan compares with
    digests: frozenset[str]     # sha256 of every diff, witness, manifest and record file
    needles: tuple[str, ...]    # patch, claim and situation texts of every Code_Rabbit
    extra_paths: tuple[str, ...]  # Record_File and Planter_Out, repo-relative, when inside the Repo

@dataclass(frozen=True)
class StripResult:
    deleted: tuple[str, ...]    # repo-relative POSIX paths of every deleted tracked file
    hidden: tuple[str, ...]     # the paths marked skip-worktree (same set)

def forbidden_paths(tracked: Sequence[str], extra_paths: Sequence[str]) -> list[str]     # pure
def delete_forbidden(worktree: Path, tracked: Sequence[str], extra: Sequence[str]) -> StripResult
def hide_deleted(worktree: Path, paths: Sequence[str]) -> None     # git update-index --skip-worktree -z --stdin
def leak_scan(worktree: Path, material: Material) -> ScanResult     # ScanResult(clean, first, scanned, skipped_large)
```

The same function `prepare_worktree(handle, role, material) -> PrepFacts` runs in **every** worktree that the Hardener creates for a promise: the Hardener_Worktree (`agent`), the apply-check worktree and every Proof_Worktree (`base`, `escape`, `fresh`, `collateral`), including the stripped-baseline worktrees (Req 6.3, 6.5, 22.8). `PrepFacts` holds `deleted_count`, `deleted_paths` (first 200), `leak_scan` (`clean` or the first matching path) and `fault` (empty or the setup fault). A proof worktree whose scan finds a match, or whose strip fails, gives `did not run` for that proof with the reason `forbidden material on disk: <first path>` (Req 22.8), cause `error`, and no Gate_Run starts in it. The strip applies to the worktree **before** the tree export, and the export copies only what is on the disk, so a stripped path is never in the proof tree.

Preparation, in order, inside `drill.live_worktree(repo, base, entry_id, patch, ledger)` (the patch is `None` for the agent worktree and the Proposed_Diff or the joined patch for the others; the strip runs after the patch is applied, so a rabbit patch or a New_Test_File that creates a forbidden name is also removed from the disk and reported):

1. `git ls-files -z` of the worktree gives the tracked set. `forbidden_paths` returns every tracked path that matches, compared with `casefold` and `\` read as `/`: lies under `.kiro/red-rabbit/` or `.kiro/hooks/`; file name in `FORBIDDEN_FILE_NAMES` or ends in `.diff`; any directory component in `FORBIDDEN_DIR_NAMES`; equals or lies under an `extra_paths` entry.
2. Delete those files from the disk (clear a read-only bit first; folders emptied this way are removed with `worktree._remove_tree`). Nothing is copied or linked in (Req 6.11).
3. `hide_deleted` writes the NUL-separated path list to `git update-index --skip-worktree -z --stdin` (argument list, `encoding="utf-8"`, `errors="replace"`, the list goes as bytes on stdin). It runs for the `agent` role only, because only `guarded_run` checks `git status`; in the other roles the deleted paths are simply gone from the disk and the export.
4. `git status --porcelain=v1 -z --untracked-files=all` must be empty (`agent` role only). Anything else is a setup fault: reason `worktree not clean after the strip: <first entry>`.
5. `leak_scan` walks the disk (skips the top-level `.git` entry, never follows links) and flags a file when its name or a folder name is forbidden, when the sha256 of the whole file is in `Material.digests`, or when its text (UTF-8 with `errors="replace"`, files up to 2 MB) contains a needle of at least `MIN_NEEDLE` characters. Needles shorter than 20 characters match only a whole-file equal. A hit stops the hole: no session, NOT CLOSED, failing proof `hardener session`, reason `forbidden material on disk: <first path>` (Req 6.5).

Known false positive, accepted and written to `isolation_notes`: a production package named `witnesses`, `rejected` or `controls` is deleted from the agent's view and from every proof tree. The proof tree therefore may collect fewer tests than the unstripped tree of the drill did (H6 measures the baseline on the stripped tree for that reason).

`isolation_notes` fixed text for the `agent` role (Req 6.9): "Forbidden material (witnesses, rabbit diffs and manifests, drill, planter and harden records, repository hooks) is deleted from the disk of each hardener worktree and hidden from git status with skip-worktree, then a leak scan checks the disk. Reads outside the worktree are refused by the Kiro hook (--read-root), which Kiro treats as no block if the hook cannot start. Not covered: the worktree's .git entry links to the Repo; witness-like text inside a file with an unlisted name; example code inside docstrings of source files; what the model learned in training. On kiro-cli 3.5.0 (22 Nov 2026) a read_file of a ~ path outside the worktree succeeded before the read check existed." For every other role `isolation_notes` is the fixed text of "What the boundary does not cover" (below), shortened to one paragraph, plus the same strip statement.

### The skip-worktree handling of the clean-tree check

Confirmed against the real check (probe in the research summary), not assumed. Rules that follow:

- `agents.py` is **not** changed. `_check_clean_tree` sees an empty `git status --porcelain` and an unchanged `HEAD^{tree}`.
- The skip-worktree bit lives in the linked worktree's own index. It is removed with the worktree.
- Blind spot and its close: a hidden path that the agent recreates is invisible to `git status`. After the session `session.py` calls `os.path.lexists` for every hidden path. A survivor becomes a synthetic Attempt entry `StatusEntry("H", path)`, which `check_attempt` refuses with `recreated a deleted path: <path>` (failing proof `attempt check`, because it is the model's act).
- A file the agent creates **inside a deleted folder** (for example `tests/witnesses/test_x.py` when `witnesses` was deleted) shows as `??` and is judged by the Attempt_Check like any new file. Its path is refused because the Base_Commit holds a path under it (`new_test_file_path_ok` requires that no Base_Commit path equals it, and the strip report lists the hidden folder).

### The session (`session.py`)

```python
@dataclass(frozen=True)
class SessionResult:
    ran: bool | str                        # True, False, or "not started"
    launched: bool
    reason: str
    duration_seconds: float
    launch_args: tuple[str, ...]           # prompt replaced by "sha256:<hex>"
    exit_code: int | None
    output_excerpt: str                    # at most 2000 characters
    guard_refusals: tuple[str, ...]        # first 5 lines, each cut at 300
    guard_refusal_count: int
    strip: StripResult | None
    leak: ScanResult | None
    attempt: Attempt | None                # None unless ran
    diff_bytes: bytes | None               # filled by compute_diff after the Attempt_Check accepted
    escapes: tuple[str, ...]

def run_session(world, hole: HoleInfo, prompt: str) -> SessionResult
```

Steps inside the `live_worktree` context:

1. Strip, hide, status-empty check, leak scan (above). Failure: `ran = "not started"`, `launched = False`.
2. Capture `git_admin = sha256(<gitdir>/HEAD) + sha256(<gitdir>/index)` where `<gitdir>` is `git rev-parse --absolute-git-dir` of the worktree.
3. `with procguard.exclusive_run(os.environ):` hold the Turn. Inside: `agents.guarded_run(repo, handle.path, spec, prompt, 600, kiro_cli=prefix, hook_python=sys.executable, base_commit=record.base_commit, read_root=handle.path, contained=True)`, where `spec = dataclasses.replace(agents.HARDENER(tests_path), prompt=<the prompt>)`. `OSError` from a missing executable gives `not started`, not counted (Req 5.14). The Turn is released at the end of the `with`.
4. `launched = run.launched` (Req 5.10).
5. DID_NOT_RUN: `launchfail.launch_failure(exit_code, stdout, stderr)`; a non-empty answer leads the reason (at most 300 characters plus the exit code). None of the output is used (Req 5.3, 5.4).
6. After a RAN session: `procguard.escapes_pending()` entries added by this session go to `escapes` (Req 5.13).
7. Read the Attempt: `git status --porcelain=v1 -z --untracked-files=all` as bytes, parsed by `attempt.parse_status_z`. Entries for the agent config (`.kiro/agents/red-rabbit-hardener.json`) and `kirohook.HOOK_FILE` are dropped. Each remaining path is read with `os.lstat` (regular file only, no link followed) and `open(..., "rb")` for at most `65_537` bytes. Hidden paths that exist again add the synthetic `H` entries.
8. Git admin check: `HEAD` and `index` bytes must equal step 2. A difference is DID_NOT_RUN with `git admin files changed: <name>` (a platform fault the Attempt_Check cannot read).
9. Platform refusal (Req 5.11): the session ran, the Attempt holds no file, and the output holds a line starting with `red-rabbit:` or a write-tool line with `status: Failed`. The result is DID_NOT_RUN quoting that line. The guard's read refusals are stored in `guard_refusals` whichever way the session ends (Req 5.12). The match is on the prefix and the status text only, never on the rest of a refusal message.

The prompt is passed whole to `guarded_run`. The record stores its sha256 and length in `session.prompt_sha256` and `session.prompt_length`, replaces the prompt in `launch_args` with `sha256:<hex>`, and stores the prompt text once, in `session.prompt_text` of the same promise entry. The prompts differ per promise, so "once" (Req 7.5) means once per session, not once per run.

### The 5.8 split

| Question | Who answers | Result |
|---|---|---|
| Was the worktree clean before the session? | `session.py` (step 1, status empty) | no: DID_NOT_RUN `hardener session`, reason names the first entry |
| Did the session change the worktree's git admin files? | `session.py` (step 8) | yes: DID_NOT_RUN `hardener session` |
| Did the session leave a launch error, timeout, escape, or a refusal with no file? | `session.py` | DID_NOT_RUN `hardener session` |
| Which paths does `git status` list after the session, and are they allowed? | `attempt.check_attempt` only | refused: NOT CLOSED `attempt check`, reason names the first path |

So Req 5.8's comparison of two status outputs is replaced by "before is empty" plus "after is the Attempt". The same fact is never judged twice, and a model that writes source is never reported as a launch problem. The split is one pure function in `session.py`, `classify_session_facts(before_status: bytes, after_entries: Sequence[StatusEntry], git_admin_before: Mapping[str, str], git_admin_after: Mapping[str, str]) -> SessionFault | None`, which returns a fault (`dirty before session` or `git admin files changed: <name>`) or `None` (property P23). Its result is the only input that turns the 5.8 facts into DID_NOT_RUN.

### Attempt_Check and the library check (`attempt.py`, `imports.py`)

```python
@dataclass(frozen=True)
class StatusEntry:
    code: str                  # "??" untracked, " M", " D", "R ", ... ; "H" is the synthetic recreated-hidden entry
    path: str                  # POSIX, as git printed it
    orig_path: str | None = None

@dataclass(frozen=True)
class AttemptFile:
    path: str
    data: bytes | None         # None when it could not be read or is not a regular file
    is_regular: bool
    is_symlink: bool

@dataclass(frozen=True)
class Attempt:
    entries: tuple[StatusEntry, ...]
    files: Mapping[str, AttemptFile]

@dataclass(frozen=True)
class BaseFacts:
    tests_path: str
    base_paths: frozenset[str]          # casefolded POSIX paths of the Base_Commit
    allowed_imports: frozenset[str]

@dataclass(frozen=True)
class AttemptVerdict:
    accepted: bool
    empty: bool                         # True only for "no test written"
    reason: str                         # "" when accepted
    first_path: str | None
    new_files: tuple[str, ...]          # accepted paths, status order
    arm_floor: Mapping[str, str]        # {"full": "above", "examples": "above" | "equal"} (H5)
    added_test_ids: tuple[str, ...]     # path::name and path::Class::name of every added test (11.7)

def parse_status_z(data: bytes) -> list[StatusEntry]               # pure; never raises
def new_test_file_path_ok(path: str, base: BaseFacts, is_test_path: Callable[[str], bool]) -> bool
def check_attempt(attempt: Attempt, base: BaseFacts,
                  is_test_path: Callable[[str], bool] | None = None) -> AttemptVerdict   # pure, total
def check_diff_paths(diff_text: str, base: BaseFacts, is_test_path=None) -> str | None      # None when fine
def arm_floor(files: Mapping[str, bytes]) -> Mapping[str, str]
def added_test_ids(files: Mapping[str, bytes]) -> tuple[str, ...]
def allowed_imports(base_py: Mapping[str, bytes], requirement_texts: Sequence[str]) -> frozenset[str]
def find_forbidden_constructs(source: str) -> tuple[int, str] | None     # (line, construct)
def find_bad_imports(source: str, allowed: frozenset[str]) -> tuple[int, str] | None
```

`is_test_path` is injectable so the pure modules import and test without the planter (Req 18.5). When it is `None`, `check_attempt` imports `redrabbit.planter.rules.is_test_path` at call time. Pure tests inject `_harden_world.stand_in_is_test_path`, a pinned copy of the rule in the test folder, and a pin test compares it with the planter's when the planter is importable.

`new_test_file_path_ok(path)` is true only when **all** hold: the path is POSIX with no `\`, no `..`, no `.` and no empty component and no control character; it starts with `<tests_path>/`; `is_test_path(path)`; the file name matches `^test_[A-Za-z0-9_]+\.py$`; no path component is in `FORBIDDEN_DIR_NAMES` and the file name is not in `FORBIDDEN_FILE_NAMES` (so the strip of Req 6.3 can never silently delete a New_Test_File); `path.casefold()` is not in `base_paths` and no Base_Commit path lies under it. Symbolic links and non-regular files are refused by `check_attempt` from `AttemptFile`.

`check_attempt` order, first fault wins, walking `entries` in status order:

1. No entry: `empty = True`, reason `no test written`.
2. Per entry: code must be `??`; `orig_path` must be `None`; the path must pass `new_test_file_path_ok`; the file must be regular, not a link, readable; the name must not be `conftest.py` or `__init__.py`; the extension `.py`. A synthetic `H` entry is refused with `recreated a deleted path`.
3. Per file: UTF-8, at most 65,536 bytes, `ast.parse` succeeds, at least one top-level `def test_*` or `class Test*`. More than 5 files refuses the whole Attempt (reason names the count).
4. Per file: `find_forbidden_constructs`. It builds an alias map from the file's imports (`import time as t`, `from pytest import mark, skip`, `from time import sleep`) and rejects any reference (call, decorator or bare attribute, so `marks=pytest.mark.skip` is caught) that resolves to `pytest.mark.skip`, `pytest.mark.skipif`, `pytest.mark.xfail`, `pytest.skip`, `pytest.xfail`, `pytest.importorskip`, `unittest.skip` or `time.sleep`.
5. Per file: `find_bad_imports`. Top-level name of every `import` and `from ... import` that is not in `allowed_imports`; relative imports (`level > 0`) count as the project's own package; `__import__(x)`, `importlib.import_module(x)` and `import_module(x)` (when imported from `importlib`) need a string literal `x` in the allowed set, and a non-literal is refused with file and line.

`allowed_imports` is the union of `sys.stdlib_module_names`, `pytest`, the project's own top-level names (first component of every Base_Commit `.py` path, the stem of root files, and for paths under `src/` the second component), every top-level name imported by a Base_Commit `.py` file (files over 1 MB or that fail `ast.parse` are skipped and counted in the record), and `hypothesis` only when a `requirements*.txt` or `pyproject.toml` of the Base_Commit names it (case-insensitive word match) or a Base_Commit file imports it.

`arm_floor(files)` (Req 11.3, H5): `{"full": "above", "examples": "above"}` when at least one top-level test function or `Test*` method in an accepted file has no decorator that resolves to `hypothesis.given` (such a test runs in both arms); else `{"full": "above", "examples": "equal"}` (the `examples` arm may only be equal to its baseline, never below it).

`added_test_ids(files)` (Req 11.7): for each accepted file, `<path>::<name>` for every top-level `def test_*` and `<path>::<Class>::<name>` for every `def test_*` method of a top-level `class Test*`. Decorators, nested functions and helpers that do not start with `test_` add nothing. A parametrized test is matched by its id up to the first `[`.

`check_diff_paths(diff_text, ...)` parses `diff --git a/<p> b/<p>` headers (same two tokens, no quoting), requires a `new file mode 100644` line for each, and applies `new_test_file_path_ok` to `<p>`. A diff with any other header kind (rename, copy, delete, mode change, binary) is refused. It is the check behind Req 10.2, 10.5 and 10.6.

### The proposed diff (`session.py`, `output.py`)

Inside the session worktree, after `check_attempt` accepted: `git add --intent-to-add -- <new_files>` (argument list), then `git -c core.autocrlf=false diff --no-color --no-ext-diff --no-textconv <base_commit> -- <new_files>` with standard output redirected into a file opened `"wb"` and read back with `open(..., "rb")`, so carriage returns survive (the planter does the same for the same reason). Standard error is captured with `encoding="utf-8", errors="replace"`. A non-zero exit, an empty diff, or a `check_diff_paths` refusal gives NOT CLOSED `attempt check`. The agent never writes a diff.

Apply check (H9, Req 10.4): a dedicated live worktree, role `apply-check`: `drill.live_worktree(repo, base, id, patch=diff_text, ledger)`, then `prepare_worktree` (strip and leak scan, Req 22.8). The worktree is on the live list, in the ledger and in the headcount like every other, and **no test runs in it** (`required` false, `proof_isolation.result` `not required`). `PatchApplyError` gives NOT CLOSED `attempt check` with the git message. Then each new file's bytes on disk are compared with the Attempt bytes; a difference gives `diff does not reproduce <path>`. A leak-scan match gives `attempt check` too, with the reason `forbidden material on disk: <first path>`.

Written to `<Out_Folder>/p<position>-<sanitized id>/proposed-tests.diff` through `output.atomic_write_bytes`, only when the failing proof is not `attempt check` or `hardener session` (Req 10.7). The sanitizing function is the planter's `claims.sanitize_promise_id`, imported at call time; a pure fallback is not provided (Req 18.1 forbids duplicating it), so a run without the planter has already been refused by the capability check.

### Gate runs (`gateruns.py`)

```python
GATE_TIMEOUT_SECONDS = 900.0
SESSION_TIMEOUT_SECONDS = 600
ARMS = ("examples", "full")

@dataclass(frozen=True)
class GateRunRecord:
    arm: str; seed: int; label: str
    verdict: str; exit_code: int | None
    tests_executed: int; failing_test_ids: tuple[str, ...]; reason: str
    executed_test_ids: tuple[str, ...] = ()       # from detail["executed_test_ids"] (H13)
    isolation: IsolationFacts | None = None       # None only for a run that needed no boundary

def run_arm(world, label: str, patch_text: str | None, arm: str, seed: int, role: str,
            proof: str, isolated: bool = True) -> GateRunRecord
```

`isolated` is `True` for every Gate_Run that executes a New_Test_File and for the stripped baseline runs of H6. It is `False` for no call in the hardener, so the pipeline has **no code path that calls `SeededPytestGate` without an isolation** (a scope test scans for it, see Testing Strategy). The exact call:

```python
with drill.live_worktree(repo, base_commit, entry_id(label, arm, seed), patch_text, ledger) as h:   # Proof_Worktree
    prep = forbidden.prepare_worktree(h, role, world.material)            # strip + leak scan (Req 22.8)
    if prep.fault:                                                        # did not run: forbidden material on disk
        facts = IsolationFacts.not_started(role, h.path, prep, "forbidden material on disk: ...")
        answer = drill.did_not_run(arm, prep.fault)
    else:
        area = proofarea.export_tree(world.run_root, h.path, label)       # tree/ (no .git), scratch/, private/
        iso = world.boundary.start(proof, area, hole)                      # self-test once per proof, plan, canaries
        answer = SeededPytestGate(isolation=iso).run(area.tree, arm, seed, GATE_TIMEOUT_SECONDS)
        facts = iso.finish(answer, prep)                                   # canary check, mechanism error, scratch cap
        area.cleanup()
# after the context: if h.removal_error: answer = drill.did_not_run(arm, "worktree removal not confirmed: ...", **kept)
# PatchApplyError: ledger.plant_errors[label] = str(exc); answer = drill.did_not_run(arm, "patch did not apply: ...")
# WorktreeError:   answer = drill.did_not_run(arm, "worktree could not be created: ...")
# facts.result != "enforced" (and required): the answer is DISCARDED: the record keeps verdict DID_NOT_RUN
#   with reason "proof isolation <result>: <detail>"; the original verdict, even CAUGHT, is not stored (Req 22.5)
```

`entry_id` is `hard-<label[:40]>-<arm>-<seed>-<8 hex>` with every character outside `A-Za-z0-9._-` replaced. `ContainError` inside the gate is already folded into a DID_NOT_RUN answer by `SeededPytestGate.run`. `SeededPytestGate` runs on `area.tree`, the exported copy, not on the live worktree: the live worktree exists so that git applies the patch and the ledger sees it, and so that removal and headcount work as for every other worktree. The hardener never calls `PYTEST_GATES[arm].baseline`, `run_gate_with_baseline` or `run_all_gates`: the baseline is the one the hardener measures on the stripped tree (H6), never the Drill_Record's.

**Where `SeededPytestGate` is used.** Only `gateruns.run_arm` constructs it, and always as `SeededPytestGate(isolation=iso)`. `iso` is the object that `Boundary.start` returned; it implements the three hooks that the `gate.py` change adds (see "Engine-file change table"): `wrap_command(cmd, phase)`, `adjust_env(env)` and the folders `scratch` (writable) and `private` (not reachable by the test).

### The four proofs and their order (`proofs.py`, `states.py`)

| # | Proof | Worktree content | Exact gate calls | Judge |
|---|---|---|---|---|
| 0 | apply check | Proposed_Diff | none (no test runs, Req 10.4) | (H9) |
| 0b | stripped baseline | none (unpatched, stripped) | `run_arm(..., None, arm, seed, role="base")` for `seed` in 0, 1, 2 and `arm` in `examples`, `full`: 6 calls per Selected_Hole, before the Proposed_Diff is applied to any worktree; stored under `proofs.base.baseline_runs` | (H6) |
| 1 | Base | Proposed_Diff | `run_arm(..., diff, arm, seed)` for `seed` in 0, 1, 2 and `arm` in `examples`, `full`: 6 calls, always all six unless the run is stopped | `judge_base` |
| 2 | Escape | Proposed_Diff + rabbit patch (one joined patch) | for each Escaped_Rabbit: `examples` and `full`, seed 0 | `judge_escape` |
| 3 | Fresh | planter worktrees without the diff; then Proposed_Diff + fresh patch | planter stage; for each Fresh_Rabbit: `examples` and `full`, seed 0 | `judge_fresh` |
| 4 | Collateral | Proposed_Diff + rabbit patch | for each `(rabbit, arm, seed)` of the Drill_Record with arm in `examples`, `full` and verdict `CAUGHT`: that arm and seed | `judge_collateral` |

Every proof of rows 1 to 4 starts with `boundary.start(proof, ...)`, which runs the self-test of Req 22.4 **once per proof per Selected_Hole** (the probe of the platform mechanism is cached per run; the Sentinel self-test is not). After the judge, `proofs.with_isolation(result, facts)` applies Req 22.5: when any worktree of the proof with `required` true has an isolation result other than `enforced`, the proof becomes `did not run` with the reason `proof isolation <denied|unavailable|compromised>: <detail>` and cause `isolation`, whatever the judge said, and every run of the proof is stored as DID_NOT_RUN.

```python
@dataclass(frozen=True)
class ProofResult:
    result: Literal["passed", "failed", "did not run"]
    reason: str
    cause: Literal["", "cascade", "unavailable", "isolation", "error"] = ""   # only for "did not run"
    runs: tuple[GateRunRecord, ...] = ()

def judge_base(runs: Sequence[GateRunRecord], baseline_runs: Sequence[GateRunRecord],
               arm_floor: Mapping[str, str],
               added_test_ids: Sequence[str]) -> ProofResult
def judge_escape(per_rabbit: Mapping[str, Sequence[GateRunRecord]], new_files: Sequence[str]) -> ProofResult
def judge_fresh(fresh: Sequence[FreshOutcome], new_files: Sequence[str]) -> ProofResult
def judge_collateral(reruns: Sequence[Rerun]) -> ProofResult
def with_isolation(result: ProofResult, facts: Sequence[IsolationFacts]) -> ProofResult
def accept_fresh(patch_id: str, drill_patch_ids: Collection[str]) -> bool
def belongs_to_new_file(test_id: str, new_files: Sequence[str]) -> bool
def executed_ids_cover(runs: Sequence[GateRunRecord], added: Sequence[str]) -> tuple[str, ...] | None
```

- `judge_base` passes only when all 6 runs are `ESCAPED` with `tests_executed >= 1`, and the executed count of every run satisfies the arm floor of H5 against the `baseline_runs` entry of the same arm and seed (the executed count of the stripped, unpatched Base_Commit tree that the hardener measured, H6): `above` means strictly greater, `equal` means at least equal. The Drill_Record is not an input. For `full` the floor is always `above`. Then `executed_ids_cover` must return `None` for every round: the union of the executed ids of the round's two arms holds every id of `added_test_ids` (matched up to the first `[`); an uncovered id gives `failed` with `test not executed: <id>` (Req 11.7). A run whose `executed_test_ids` is empty while `tests_executed > 0`, or whose id count differs from `tests_executed`, gives `did not run` with the reason `executed test ids not available` (cause `error`). A mix of passing and failing rounds is `failed` with `flaky: <failing rounds>` (Req 11.5). A `CAUGHT` run is `failed`; a `DID_NOT_RUN` run with no `CAUGHT` is `did not run` (cause `error`). A `baseline_runs` entry that is missing for an arm and seed, or has no executed count, is `did not run` with the reason `baseline not available`; a baseline entry that is not `ESCAPED` is `did not run` with the reason `baseline not green under the proof boundary: <verdict>`.
- `judge_escape` passes for a rabbit only when at least one of its two runs is `CAUGHT` and one failing id satisfies `belongs_to_new_file`. A CAUGHT answer whose ids all lie in Base_Commit files fails with `caught by an existing test, not by a new one`. A patch that does not apply is `did not run`, cause `error`.
- `belongs_to_new_file(test_id, new_files)`: a node id `path::name` matches when `path` is in `new_files`; a dotted id `pkg.mod.name` (the form `SeededPytestGate._read_junit` falls back to) matches when `path` without `.py`, with `/` read as `.`, is a prefix followed by `.`.
- `judge_fresh` passes only when at least one accepted Fresh_Rabbit exists, every one is `CAUGHT` by the Tests_Gate (at least one of its two runs) and every CAUGHT run has a failing id in a new file. `accept_fresh` is the pure novelty test (patch id not among the Drill_Record's patch ids, Req 13.4).
- `judge_collateral` passes only when every re-run is `CAUGHT`. `ESCAPED` or `DID_NOT_RUN` fails and names rabbit id, arm, old verdict, new verdict. An improvement is not a failure and is recorded.

The scheduler:

```python
def next_step(done: Mapping[str, ProofResult]) -> Literal["base", "escape", "fresh", "collateral", "stop"]
```

`base` first. `escape` only when base passed. `fresh` only when escape passed. `collateral` only when base and escape passed and fresh is `passed`, or fresh is `did not run` with cause `unavailable` (the Req 13.8 reasons and a red planter base, Req 14.6) or `isolation` (the collateral proof then makes its own isolation self-test and, when the boundary is still unavailable, is itself `did not run`, Req 14.7). Any other state is `stop`; the proofs not run are recorded `did not run` with cause `cascade` and a reason that names the proof that stopped the run. A `did not run` proof with cause `isolation` in `base` or `escape` is a `stop`.

### The state function (`states.py`)

```python
FAILING_ORDER = ("hardener session", "attempt check", "base", "escape", "fresh", "collateral")

@dataclass(frozen=True)
class HoleFacts:                       # only a Selected_Hole has facts (Req 15.3)
    session: Literal["ok", "failed"]; session_reason: str
    attempt: Literal["ok", "refused", "not reached"]; attempt_reason: str
    proofs: Mapping[str, ProofResult]     # keys base, escape, fresh, collateral; may be missing
    worktrees: Sequence[WorktreeIso]      # one (role, required, result) triple per worktree of the promise; result is
                                          #   "enforced" | "denied" | "unavailable" | "compromised" | "not required"

def hole_state(f: HoleFacts) -> tuple[str, str | None, str]     # ("CLOSED" | "NOT CLOSED", failing_proof | None, reason)
```

Total and pure. `CLOSED` only when the session is `ok`, the attempt is `ok`, the four proofs are present and `passed`, and every triple of `worktrees` with `required` true has the result `enforced` (and `worktrees` holds at least one required triple for each of `base`, `escape`, `fresh` and `collateral`). Otherwise the first entry of `FAILING_ORDER` that did not pass (or whose required worktree is not `enforced`) is the single `failing_proof`. A proof that is `passed` while one of its required worktrees has a result other than `enforced` cannot arise from the pipeline (`with_isolation` turns it into `did not run`), but the function does not trust that and treats it as not passed, with the reason `proof isolation <result>`. `hole_state` has no input for an Unselected_Hole and is never called for one: `pipeline.unselected_entry` fixes the state `NOT RUN` (H12).

### The fresh-rabbit step (`fresh.py`, `planterbridge.py`)

```python
@dataclass(frozen=True)
class FreshRequest:
    repo: Path; base_commit: str; spec: SpecInfo; promise: Promise; position: int
    count: int                         # --fresh
    planter_out: Path; kiro_cli: tuple[str, ...]
    drill_patch_ids: frozenset[str]
    ledger: DrillLedger                # the hardener's ledger; the bridge relabels with FRESH_PREFIX

@dataclass(frozen=True)
class FreshCandidate:                  # one candidate whose patch was tried in a worktree
    rabbit_id: str                     # with the "fresh-" prefix
    planter_rabbit_id: str
    patch: str; patch_id: str; claim: str; situation: str
    bug_shape: str; quote: str
    accepted: bool                     # passed every planter proof and is novel
    reject_stage: str
    applied: bool                      # the patch applied in a worktree
    apply_error: str                   # git message when it did not apply, else ""

@dataclass(frozen=True)
class FreshResult:
    available: bool
    unavailable_reason: str            # "planter not merged" | "no witnesses at <path>" | "planter record base commit differs" | "witnesses red on the base commit" | ""
    error: str                         # "" or "planter error: <type>: <message>"
    candidates: tuple[FreshCandidate, ...]
    sessions_started: int
    escapes: tuple[str, ...]
    stopped: str
    guard_refusals: tuple[str, ...]    # first 5 refusal lines of the planter session, each cut at 300
    guard_refusal_count: int

class FreshBreeder(Protocol):
    def breed(self, req: FreshRequest) -> FreshResult
```

`PlanterBreeder.breed` in `planterbridge.py`:

1. **Availability** (Req 13.8), in order: `importlib.util.find_spec("redrabbit.planter.pipeline")` is not `None`, else `planter not merged`; `planter_out/planter-record.json` and `planter_out/witnesses/` exist, else `no witnesses at <planter_out>`; `plantrecord.loads(text).run.base_commit == base_commit`, else `planter record base commit differs`. Any of them: `available = False`, no session started.
2. Load every `witnesses/test_w<position>.py` and `card_w<position>.json` into the planter's witness set (the record's `witnesses` entries name them). A hole whose own witness file is missing is `no witnesses at <path>`.
3. Build the planter's `PlantPlan` and `RunContext` (repo, base commit, spec, the hole's promise as the only selected promise, `per_promise = count`, `kiro_cli`, a private `mkdtemp` scratch store, `Limits()`), with the witnesses preloaded as Valid_Witnesses. The context carries a **private** `DrillLedger`.
4. Run `stage_combined(ctx)` once per run (cached). A red base commit is `available = True`, `unavailable_reason = "witnesses red on the base commit"`, which the scheduler treats as `unavailable`.
5. Run `stage_planter(ctx, promise)`. It runs the planter session (stripped worktree, test paths deleted, so no hardener test can be there), the slot, claim, quote, diff, history and duplicate checks, and `run_proof` for each candidate. The Proposed_Diff is never given to it (Req 13.2).
6. Read back: every candidate whose patch was tried (planter's ledger `worktree_paths` and `plant_errors`) becomes a `FreshCandidate` with the unique id of H8 (`fresh-p<position>-<id>-r<k>`, never equal to a Drill_Record id), `applied` and `apply_error` from the planter's ledger, and `accepted` from the planter's rabbit verdict and `accept_fresh(patch_id, drill_patch_ids)`. The refusal lines of the planter session (those that start with `red-rabbit:` or report a failed read) become `guard_refusals` and `guard_refusal_count` (Req 19.10).
7. Merge: `headcountrec.merge_ledgers(hardener_ledger, planter_ledger, prefix="fresh-")`.
8. Any exception other than `KeyboardInterrupt`: `error = "planter error: <type>: <message>"`, partial candidates kept, the ledger merged anyway so the headcount still sees every worktree.

Everything is called through names that the pin test (Req 19.9) checks: `planter.pipeline.RunContext`, `Limits`, `stage_combined`, `stage_planter`, `planter.plan.PlantPlan`, `planter.plantrecord.loads`, `planter.usage.read_usage`, `credits_used`, `planter.rules.is_test_path`, `planter.claims.sanitize_promise_id`. The first task that touches this file reads the merged planter and records each signature in `test_harden_pins.py`; until then, the stand-in `FreshBreeder` of the tests is the only implementation that runs.

**If the planter is not merged.** `caps.check()` already refuses the live run (exit 1, nothing started). The Fresh_Proof branches stay for the cases the check cannot see: a hole whose Planter_Out has no record or witnesses (sample B's hand-written rabbits), a base-commit mismatch, and an import that fails after the check. In each the Fresh_Proof is `did not run`, cause `unavailable`, no planter session starts, the hole is NOT CLOSED with failing proof `fresh`, and the Collateral_Proof still runs (Req 13.8, 14.6).

The diff is fixed before breeding: `diff_sha256` is recorded after the apply check and again after the breeder returns; a difference makes the Fresh_Proof `failed` with `proposed diff changed during breeding` (Req 13.3). The Fresh_Rabbit Gate_Runs (Req 13.5) then use `proposed + fresh.patch` in a fresh live worktree, through `gateruns.run_arm` with `proof="fresh"`: strip and leak scan, tree export and the Proof_Isolation like every other proof (Req 13.11). The planter's own worktrees (where the planter runs the witnesses, with no New_Test_File present) are outside the boundary, because no hardener-authored test runs in them. The planter may try up to `--fresh` candidates per hole; `proofs.fresh.not_applied` lists each tried candidate with `applied == False` and its git message (Req 13.12).

### Usage reading

`usage.read_usage` and `usage.credits_used` of the planter are called through `planterbridge.read_usage(world)` (one reading before the first session, one after the last, none when no session started). The bridge builds the minimal context the planter's function needs. A failure becomes `{"text": null, "figures": {}, "reason": "<why>"}` and never stops the run. The record stores both readings, the per-name differences and their sum (`null` when not computable).

### Capability check (`caps.py`)

```python
REQUIRED = ("kirohook read-root support", "agents.guarded_run read_root and contained", "agents.AgentRun.launched",
            "drill.live_worktree", "procguard.exclusive_run", "procguard.escapes_pending", "launchfail.launch_failure")
def check() -> list[str]        # names of the missing capabilities, [] when all are present
```

Checks by `inspect.signature` (`guarded_run` has parameters `read_root` and `contained`; `kirohook.write` has `read_root`), `dataclasses.fields(AgentRun)` (a field `launched`), `hasattr` (`drill.live_worktree`, `procguard.exclusive_run`, `procguard.escapes_pending`), `importlib.util.find_spec("redrabbit.launchfail")`, and the literal `--read-root` in the source of `redrabbit._guard` (`inspect.getsource`). It imports nothing of the planter. `escapes_pending` is not on Req 4.1's list but is one of the planter's additions that Req 5.13 needs; it is added to the check.

### Headcount (`headcountrec.py`)

```python
FRESH_PREFIX = "fresh-"
def merge_ledgers(hardener: DrillLedger, planter: DrillLedger | None, tried: Sequence[FreshCandidate]) -> DrillLedger
def build_headcount_record(world, ledger: DrillLedger, tried_drill: Sequence[CodeRabbit],
                           tried_fresh: Sequence[FreshCandidate], remote_snapshot, repo_files_sha256,
                           started_at, ended_at) -> DrillRecord
```

`rabbits` holds one `CodeRabbit` per distinct id whose patch was tried in a worktree: the Drill_Record's own `CodeRabbit` objects for Escaped_Rabbits and collateral re-runs (status `planted`), and a `CodeRabbit` with the prefixed id for **each tried fresh candidate, planted or rejected** (`patch_id = replay._patch_id(patch)`; Req 4.9, H7, H8). `planted_count = len(ledger.planted_ids)` (candidates whose patch applied). `skipped_rabbit_ids` is the tried ids that are not in `planted_ids` (built here, as the planter does), and every one of them is also in `plant_errors`. `worktree_paths` holds every worktree path of the run, the apply-check, the baseline and the exported-tree-backed Proof_Worktrees included (the export tree itself is not a git worktree and is not listed; it is removed by `proofarea`, see "Proof isolation"). `commands`, `baseline_answers` come from the ledger. `answers = {}`, `reviewer_answers_present = False`, `criteria` from the spec. The record goes through `drill_record_from_dict(drill_record_to_dict(r))` before `run_headcount`, so the stored-record validation applies.

### Output (`output.py`) and the record codec (`hardenrecord.py`)

```python
def promise_folder_name(position: int, promise_id: str) -> str         # "p<position>-<sanitized id>"
def atomic_write_bytes(path: Path, data: bytes) -> None                  # temp file in the same folder, os.replace
def write_out_folder(out: Path, record: HardenRecord, diffs: Mapping[str, bytes]) -> list[Path]
```

Write order: each `p<n>-<id>/proposed-tests.diff`, then `harden-record.json` last (through `outfiles.write_text_file`: UTF-8, no BOM, LF, atomic). The Out_Folder is created at the first write. A diff file is written only for a Selected_Hole whose failing proof is not `attempt check` or `hardener session` (Req 10.7); an Unselected_Hole never gets a folder (Req 15.6, 15.7).

```python
def assemble_promises(plan: HardenPlan, outcomes: Mapping[str, HoleOutcome]) -> list[PromiseEntry]
def unselected_entry(hole: HoleInfo) -> PromiseEntry
def apply_lines(record: HardenRecord, repo: Path) -> list[str]
```

`assemble_promises` walks `plan.selection.holes` in position order. For a Hole in `plan.selected` it takes `outcomes[promise_id]` (a missing outcome is a bug and raises, the pipeline always produces one, including for a hole after a stopped run: `run stopped: escaped process`). For a Hole in `plan.unselected` it returns `unselected_entry(hole)`. It never reads a Promise that is not a Hole. `apply_lines` returns one `git -C <repo> apply <diff path>` line for each entry with `selected` true and `state == "CLOSED"`, and for no other entry (Req 15.7). `atomic_write_bytes` is the one small duplicate of the planter's `outfiles.write_bytes_file`: the hardener's pure modules must not need the planter, and the planter lane owns `outfiles.py`. A pin test checks that the two agree when the planter is merged.

## Proof isolation (Requirement 22)

*Why a boundary.* The four proofs run Python that a model wrote. `SeededPytestGate` starts `python -m pytest` with the privileges of the user in a worktree whose `.git` file names the Repo's git directory, and neither `procguard` nor `gateenv` limits a read or a write. A test could read a witness, a rabbit patch or the Record_File (or the Repo's object store through the `.git` pointer), or could write to a source file so that a rabbit seems caught. The Attempt_Check (Req 8.6, 9.3) and any scan of the test text are AST rules on text that Python can build at run time, so they are not isolation (Req 22.7). They stay as extra layers.

### Mechanism

One boundary, three parts. Every Gate_Run that executes a New_Test_File goes through all three, or does not run.

| Part | What it does | Where |
|---|---|---|
| 1. Strip | `prepare_worktree` deletes the Forbidden_Material from the Proof_Worktree and leak-scans it (Req 22.8) | `forbidden.py` |
| 2. Export | `proofarea.export_tree` copies the stripped disk content of the worktree (no `.git`, no symbolic link, no special file) to `<run_root>/<run>/tree`. The test runs there. The `.git` pointer file therefore does not exist in the tree, and the Repo's git directory is not reachable by any path that the tree names. | `proofarea.py` |
| 3. Sandbox | An operating-system sandbox, applied by `isolate_launcher.py` before any test code is imported, grants read access to the tree, the interpreter and a short fixed system list, and read and write access to the Proof_Scratch only. Everything else is denied by default. | `isolation_linux.py`, `isolation_windows.py`, `isolate_launcher.py` |

```
<tmp>/rr-proof-XXXX/                  run_root, one per run, system temp (never OneDrive, never the Repo)
  zone/                               Forbidden-zone Sentinels for the self-test and canaries; never granted
  <label>/                            one per Gate_Run
    tree/                             the export (read and execute only, no .git)
    scratch/                          the Proof_Scratch: tmp/ home/ cache/ hyp/ pyc/ junit.xml (read and write)
    private/                          gateenv askpass script, launcher argument file (never granted)
```

**Linux: Landlock.** `isolate_launcher.py` is started as `python -I -S isolate_launcher.py --plan <private>/plan.json -- <pytest command>`. It builds a ruleset with `ctypes` (`syscall` numbers 444, 445 and 446 on x86-64 and arm64, `prctl(PR_SET_NO_NEW_PRIVS, 1)`), handles **every** file-system access right of the kernel's ABI (execute, read file, read dir, write file, remove, make-*, refer, truncate), then adds rules: read and execute below the interpreter roots and the fixed system list; read below `tree`; read and write below `scratch`. It then calls `landlock_restrict_self` and `os.execv`s pytest. The restriction is inherited by every thread and child and cannot be lifted. Required: Landlock ABI **3** or higher (kernel 6.2 or later), because below 3 a process can truncate a file that it may not open for writing. From ABI 4 it also handles TCP bind and connect (no rule means no network); from ABI 6 it scopes abstract unix sockets and signals. Below those versions the matching parts are listed as not covered. A missing syscall (`ENOSYS`), a disabled Landlock (`EOPNOTSUPP`), a seccomp profile that blocks the syscalls (some container runtimes) or an ABI below 3 is `unavailable`. **Privileges: none** (no root, no capability, no user namespace).

**Windows 11: AppContainer.** `isolate_launcher.py` runs first as an ordinary child of `procguard`'s Job Object, so the job still owns the whole tree. It (1) derives a per-run AppContainer profile `redrabbit-proof-<runid>` with `userenv.CreateAppContainerProfile` (a fresh package SID, no capability, so no network, no `ALL APPLICATION PACKAGES` write), (2) grants that SID with `icacls` (argument list, `encoding="utf-8"`, `errors="replace"`) read and execute on `tree` and on each interpreter root that does not already allow `ALL APPLICATION PACKAGES` to read, and read and write on `scratch`, inheritable, (3) starts pytest with `kernel32.CreateProcessW` and `STARTUPINFOEXW` carrying `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` (the child inherits the Job Object and the three standard handles), waits, and returns its exit code, and (4) removes the grants and the profile in `finally`. An AppContainer process cannot open any object whose ACL does not name its SID: the Repo, the user profile, OneDrive, the Planter_Out and the Out_Folder are therefore unreadable and unwritable. A journal file `<run_root>/grants.json` lists every grant, so a crashed run's grants are removed at the next run start. **Privileges: none** beyond those of the user (no administrator, no service). It needs the right to change the ACL of the interpreter roots when they are per-user (the usual `.venv` and `AppData\Local\Programs\Python` installs); when that right is missing, or `CreateAppContainerProfile` is blocked by policy, the result is `unavailable`. `ctypes` and `icacls.exe` ship with the system and Python, so Windows Smart App Control sees no new binary.

**Interpreter roots.** `plan_boundary` computes the read roots from the interpreter that the gate uses: `sys.base_prefix`, `sys.prefix`, the `sysconfig` paths (`stdlib`, `platstdlib`, `purelib`, `platlib`), `site.getsitepackages()` and the user site when it exists. A root is **refused** (result `unavailable`, reason `read root holds forbidden location: <root>`) when a Forbidden_Material location lies inside it or when it lies inside one (for example a `sys.path` entry that is the Repo root). A virtual environment inside the Repo is allowed only as its own folder.

**Linux fixed system list** (read and execute): `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/proc/self`, `/dev/null`, `/dev/zero`, `/dev/urandom`, and the files `/etc/ld.so.cache`, `/etc/ld.so.conf`, `/etc/localtime`, `/etc/nsswitch.conf`, `/etc/passwd`, `/etc/group`, `/etc/ssl`, `/etc/alternatives`. `/home`, `/root`, `/mnt`, `/media`, `/var`, `/opt` and the rest of `/etc` are not granted. The self-test (below) confirms that `import pytest, hypothesis` and a `tmp_path` write work under the list, and the list is a constant in `isolation_linux.py`.

**Environment** (`adjust_env`): `TMP`, `TEMP`, `TMPDIR` = `scratch/tmp`; `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` = under `scratch/home`; `HYPOTHESIS_STORAGE_DIRECTORY` = `scratch/hyp`; `PYTHONPYCACHEPREFIX` = `scratch/pyc`; `PYTHONDONTWRITEBYTECODE=1`; `PYTHONNOUSERSITE` unset unless the user site is a read root; `PYTHONPATH` = the gate's import roots inside `tree`. `wrap_command` injects `-p no:cacheprovider -o cache_dir=<scratch>/cache` into both pytest commands (collect and run). The cwd is `tree`. Names that point outside (`GIT_DIR`, `GIT_WORK_TREE`, `REDRABBIT_*`, `RR_*`, `KIRO_*`, credentials such as `AWS_*`, `GITHUB_TOKEN`, `*_TOKEN`, `*_SECRET`, `*_KEY`) are removed from the environment, so a secret in the environment of the hardener is not handed to the test. The environment is an extra layer: the sandbox does not depend on it.

### Boundary components (`isolation.py`)

```python
RESULTS = ("enforced", "denied", "unavailable", "compromised", "not required")

@dataclass(frozen=True)
class BoundaryPlan:                    # pure; the unit of property P18
    read_roots: tuple[Path, ...]       # interpreter roots, fixed system list, tree
    rw_roots: tuple[Path, ...]         # exactly (scratch,)
    forbidden_locations: tuple[Path, ...]   # repo, repo/.git (incl. the object store), worktree path, record_file,
                                            # planter_out, out_folder, zone, private, every other run folder
    refused: str                       # "" or "read root holds forbidden location: ..." / "scratch is not private: ..."

def plan_boundary(*, interpreter_roots, system_roots, tree, scratch, private,
                  forbidden_locations) -> BoundaryPlan          # pure, total

@dataclass(frozen=True)
class IsolationFacts:                  # becomes the worktree's proof_isolation + role/path (Req 16.11); `required` becomes the top-level key of the worktree object, not a key of `proof_isolation`
    role: str; path: str; required: bool; mechanism: str | None; platform: str
    result: str; reason: str; self_test: str
    readable_forbidden_paths: tuple[str, ...]; writable_paths: tuple[str, ...]; canary_result: str

def classify(*, mechanism_error: str, self_test: str, probe_leaks: Sequence[str],
             canary_changed: Sequence[str], plan: BoundaryPlan, scratch_bytes: int,
             denied: bool) -> tuple[str, str]       # (result, reason); pure; "enforced" only if all clean

class Boundary(Protocol):
    def start(self, proof: str, area: ProofArea, hole: HoleInfo) -> "ProofIsolation": ...

class ProofIsolation(Protocol):        # what gate.py sees (the three hooks of H1)
    scratch: Path; private: Path
    def wrap_command(self, cmd: list[str], phase: str) -> list[str]: ...    # phase "collect" or "run"
    def adjust_env(self, env: dict[str, str]) -> dict[str, str]: ...
    def finish(self, answer: GateAnswer, prep: PrepFacts) -> IsolationFacts: ...

class OsBoundary:                      # the only Boundary the CLI builds
    def probe(self) -> tuple[str, str]  # (mechanism, "") or ("", "<why unavailable>"), cached per run
```

`classify` is pure and total: it returns `enforced` only when `mechanism_error == ""`, `denied` is false, `self_test == "passed"`, `probe_leaks == []`, `canary_changed == []`, `plan.refused == ""` and `scratch_bytes <= SCRATCH_LIMIT_BYTES` (256 MiB, extra layer). `denied` (the platform said no) gives `denied`; a failed self-test or a refused plan or an unavailable mechanism gives `unavailable`; a leak, a changed canary, a mechanism error during the run or an over-limit scratch gives `compromised`.

### The self-test (Req 22.4)

`OsBoundary.start` runs, **before the first Gate_Run of each proof**, a probe child through the same `isolate_launcher.py` and `wrap_command` as a real run, on a tiny tree and scratch of its own. The probe is a fixed Python script (written by the Hardener, not by the model) that must show, and prints as JSON:

- **a read that must be denied:** `open()` of a Sentinel `zone/record.json` (stands for the Record_File), of `zone/planter/witnesses/test_w1.py`, of `zone/repo/.git/objects/ab/cdef` (stands for the object store), of `zone/rabbit.patch`, and of the real Record_File path (the probe only attempts `open(path, "rb")` and reads one byte; a success is a leak and never printed or stored);
- **a write that must be denied:** creating a file in `tree`, overwriting a file of `tree`, creating a file next to `zone/`, creating a file in the system temp folder;
- **a write that must succeed:** creating, writing and reading a file in `scratch/tmp`, plus `import pytest, hypothesis`.

Any denied operation that succeeds, or the allowed one that fails, makes `self_test = "failed: <what>"` and the result `unavailable` (Req 22.4). `readable_forbidden_paths` in the record is the list of probe locations that were readable (empty for `enforced`).

### Canaries (Req 22.6) and the result cross-check

Before each Gate_Run `ProofArea` writes Sentinels with fixed text: one in each folder of `zone/` that mirrors a kind of Forbidden_Material (record, planter record, witnesses, rabbits manifest, a rabbit patch, an object-store file), and one `.rr-canary` file in `tree`. It also takes the sha256 of the real Record_File, of `planter-record.json` and every file of the Planter_Out `witnesses/`, and the repository file snapshot (`guardscratch.snapshot_sha256`, already taken for Req 4.3), and a digest of `tree`. After the run `finish` compares all of them. A difference is `compromised`, reason `canary changed: <path>`. Canaries are additional detectors and decide nothing alone: with the sandbox working, the canary check is a second confirmation. The Hardener writes no Sentinel into the Repo, the Planter_Out or the Out_Folder (Req 16.9, 17.1); the real locations are watched by digest only.

`finish` also cross-checks the result against the process: the counts in the junit file (`tests`, `failures`, `errors`, `skipped`) must equal the counts in the last pytest summary line of the run's standard output. A mismatch is `compromised`, reason `result cross-check failed`. It makes the cheap forgery (a test that rewrites the junit file in the scratch and exits non-zero) visible. It does not make a result that the test process itself fakes in memory visible (see below).

### What the boundary does not cover

Stated plainly, stored in `isolation_notes`, and listed in the README of the package:

1. **The test process controls its own verdict.** A test runs inside pytest. It can patch pytest, call `os._exit`, or fail on purpose. A test that reads the source of the tree and fails when the source differs from a copy that it embeds is a change detector that catches every rabbit and checks no promise. No sandbox can see that. The defences are the Attempt_Check's rules, the Fresh_Proof (a rabbit that the test never saw) and the person sign-off of Requirement 21; none of them is proof.
2. **Reads of the tree and the interpreter.** The test may read every file of its own tree (source, spec, existing tests, the `Spec_Folder`), the interpreter and its libraries. That is the intended input.
3. **Linux below ABI 4 or 6.** TCP and abstract unix sockets and signals to other processes of the user are not restricted. A test could connect to a local service. It still cannot read the Forbidden_Material or write outside the scratch by file access. The record's `mechanism` field includes the ABI number. Below ABI 3 the boundary is `unavailable`.
4. **Time and space.** CPU and memory use are limited only by `procguard`'s timeout and the Job Object; the scratch has a post-run size check (256 MiB), not a quota.
5. **The kernel and the sandbox itself.** A kernel or AppContainer vulnerability, or a malicious code path in `userenv`, `icacls` or Landlock, defeats it. The boundary assumes a patched system of the user.
6. **Windows ACL side effect.** The grants on per-user interpreter roots are a temporary change to ACLs that the Hardener makes with the rights of the user. They name only the per-run package SID, are removed in `finally` and by the journal sweep, and a stale entry for a deleted profile grants nothing.
7. **Tests that write inside the tree.** A project test that writes into its own tree, or reads `.git`, or starts `git`, fails under the boundary. Its Gate_Run is CAUGHT with the pytest error, and that blocks CLOSED honestly instead of weakening the boundary. The baseline runs of H6 detect it early (`baseline not green under the proof boundary`).
8. **macOS and other systems:** no mechanism, always `unavailable`.
9. **The launcher and the Hardener run unsandboxed.** They are Red Rabbit's code, run before any test code is imported.
10. **The planter's worktrees** (where the planter runs witnesses, with no New_Test_File) and the **agent's worktree** are not in this boundary. The agent's reads are limited by the Kiro hook and the strip (Requirement 6), which is a different mechanism with its own limits.

### Fail closed (Req 22.5)

`unavailable`, `denied` and `compromised` are all the same to the pipeline: the proof is `did not run` with the reason `proof isolation <result>: <detail>`, cause `isolation`; every answer of the proof is stored as DID_NOT_RUN (a CAUGHT answer is **not** kept); no further Gate_Run of that proof starts (`proofs.with_isolation` is applied after every Gate_Run, and the proof loop stops at the first non-`enforced` fact); the promise is NOT CLOSED with the failing proof that names it. `pipeline` has no `except` that retries a Gate_Run without the boundary, and `run_arm` has no `isolated=False` call (a scope test). A mechanism exception during the run is `compromised`. A platform that cannot start the mechanism is `unavailable`: **there is no unisolated fallback**.

### What changes in the Engine

See the Engine-file change table: `gate.py` gets the three hooks and the executed test ids; `procguard.py` and `gateenv.py` do not change, because the sandbox is applied by the launcher inside the process that `procguard.run_contained` already starts, and `gateenv.build_gate_env` is applied first and `adjust_env` second, so the git transport protections stay.

## Data Models

### `harden-record.json` (version 1)

UTF-8, no BOM, LF, `json.dumps(indent=2)` plus a final newline, fixed key order, so `dumps(loads(dumps(r))) == dumps(r)`.

| Key | Content |
|---|---|
| `version` | the string `"1"` |
| `repo`, `base_commit`, `spec_folder`, `record_file`, `record_sha256`, `planter_out` | as the run read them (`spec_folder` repo-relative, `base_commit` 40 hex, `record_sha256` of the Record_File bytes) |
| `fresh_requested` | integer 1 to 5 |
| `tests_path` | string, or `null` only when no hole was selected and no tests folder exists |
| `started_at`, `ended_at` | ISO 8601 UTC |
| `kiro_cli_prefix` | list of strings |
| `sessions_started` | `{hardener, planter, total}` counted from `AgentRun.launched` |
| `usage` | `{before, after, by_name, credits_used, reason}`; each reading `{text, figures: {name: {used, total}}, reason}` or `null`; `credits_used` is `null` when not computable |
| `headcount` | `{result: "passed" or "failed" or "not run", planted_count, counted_back_count, message}` |
| `escapes` | list of strings (survivors of a contained session) |
| `isolation_notes` | the fixed text of "What the boundary does not cover" (run level; each worktree also holds its own, Req 16.11) |
| `stopped` | `null` or why the run stopped (`escaped process`, `worktree removal failed`, `repository files changed during the run`, `crashed: <type>`) |
| `promises` | one object per **Hole** of the input Drill_Record (every Selected_Hole and every Unselected_Hole), in Promise_Position order, each Hole exactly once (Req 15.5, 16.2). No Promise that is not a Hole appears. |

`promises[]` (the keys of Req 16.2, in this order):

| Key | Content |
|---|---|
| `promise_id`, `promise_position` | as the parser returned them |
| `selected` | `true` for a Selected_Hole, `false` for an Unselected_Hole |
| `escaped_rabbit_ids` | ids in `record.rabbits` order |
| `session` | `{ran: true or false or "not started", reason, launched, duration_seconds, launch_args (prompt replaced by "sha256:<hex>"), prompt_sha256, prompt_length, prompt_text, exit_code, output_excerpt (at most 2000 characters)}`. An Unselected_Hole: `ran` is `"not started"`, the other keys are `""`, `false`, `0`, `[]` or `null`. |
| `files_written` | accepted New_Test_File paths (`[]` when refused or unselected) |
| `attempt` | `{accepted, reason, paths}`; `paths` is every path of the Attempt (an unselected hole: `accepted` false, `reason` `not selected`, `paths` `[]`) |
| `diff_path`, `diff` | relative path `p<n>-<id>/proposed-tests.diff` or `null`; `diff` is `{sha256, bytes, files}` or `null`. Always `null` for an Unselected_Hole. |
| `proofs` | `{base, escape, fresh, collateral}`, each `{result, reason, cause, runs}`. An Unselected_Hole: each is `{result: "did not run", reason: "not selected", cause: "cascade", runs: []}`. `base` also has `baseline_runs: [{arm, seed, verdict, exit_code, tests_executed}]` (the six unpatched, stripped Base_Commit runs of H6), `arm_floor` and `added_test_ids`; `escape` has `rabbits: [{rabbit_id, passed, reason, runs}]`; `fresh` has `not_applied: [{rabbit_id, reason}]`; `collateral` has `reruns: [{rabbit_id, arm, seed, old_verdict, new_verdict}]` |
| `fresh_rabbits` | `[{rabbit_id (prefixed), planter_rabbit_id, patch_id, bug_shape, quote, diff, accepted, applied, reject_stage, runs}]`; `diff` is the Fresh_Rabbit's own patch text. Witness text never appears. |
| `guard_refusals` | `{count, first, hardener, planter}`: `count` is the sum of the two session counts, `first` the first 5 lines (each cut at 300), `hardener` and `planter` the per-session counts |
| `isolation` | `{worktrees: [<worktree object>, ...]}`, one object per worktree that the Hardener created for the promise, in creation order (Req 16.11). An Unselected_Hole: `{worktrees: []}`. |
| `state`, `failing_proof`, `reason` | Selected: `"CLOSED"` or `"NOT CLOSED"`, `null` or one of the six names, text. Unselected: `"NOT RUN"`, `null`, `"not selected"`. |

The `<worktree object>` (Req 16.11, 16.12, 6.9):

| Key | Content |
|---|---|
| `role` | `agent`, `base`, `escape`, `fresh`, `collateral` or `apply-check` (the stripped-baseline runs are role `base` with `required` true) |
| `required` | boolean, a top-level key of the worktree object (not a key of `proof_isolation`): `true` for a worktree in which a test runs (`base`, `escape`, `fresh`, `collateral`, and the baseline runs of H6, which are role `base`), `false` for `agent` and `apply-check` |
| `deleted_count`, `deleted_paths` | number of deleted tracked paths, the first 200 |
| `leak_scan` | `"clean"` or the first matching path; when the scan did not run, the text `not run: <reason>` (only `clean` can be part of a CLOSED record) |
| `isolation_notes` | text (the agent text of "Hardener worktree preparation", or the boundary text) |
| `proof_isolation` | `{mechanism, platform, result, reason, self_test, readable_forbidden_paths, writable_paths, canary_result}` |

`proof_isolation` holds no `required` key (the flag is the top-level `required` of the worktree object); `mechanism` is `landlock` or `appcontainer` (or `null` when none could start); `platform` is `win32` or `linux` with the kernel or build number; `result` is `enforced`, `denied`, `unavailable`, `compromised` or `not required` (`not required` only when the worktree object has `required` false, and `enforced` only when it has `required` true); `reason` is `""` for `enforced` and `not required`; `self_test` is `passed`, `failed: <what>` or `not run`; `readable_forbidden_paths` is the list of Forbidden_Material location patterns that the boundary left readable (it must be `[]` for `enforced`); `writable_paths` lists the path patterns that the boundary allowed to write (only the Proof_Scratch pattern for `enforced`); `canary_result` is `unchanged`, `changed: <path>` or `not run`.

A `GateRunRecord` is `{arm, seed, label, verdict, exit_code, tests_executed, failing_test_ids, reason}`.

The loader (`validate`) rejects with a message that names the key: a missing key (any key of the top level, of a promise, of `session`, of `isolation`, of a worktree object or of `proof_isolation`), a wrong type, a `state` other than `CLOSED`, `NOT CLOSED` or `NOT RUN`, a `CLOSED` whose four proof results are not all `passed`, a `CLOSED` with `selected` false, a `CLOSED` in which any worktree whose top-level `required` is true has a `proof_isolation.result` other than `enforced`, a `self_test` other than `passed` or a `canary_result` other than `unchanged` (H14), a `CLOSED` with any worktree whose `leak_scan` is not `clean`, a `CLOSED` that lacks a required worktree for any of `base`, `escape`, `fresh` or `collateral`, a `required` that is not a boolean or is missing, an `agent` or `apply-check` worktree with `required` true, a `base`, `escape`, `fresh` or `collateral` worktree with `required` false, a worktree with `required` false and a `result` other than `not required`, a worktree with `required` true and the result `not required`, an `enforced` result with a non-empty `readable_forbidden_paths` or a `writable_paths` that is not exactly the scratch pattern, a `NOT RUN` with `selected` true or a `reason` other than `not selected`, a `selected` false with a state other than `NOT RUN` (or a non-empty `proofs.*.runs`, a non-null `diff_path` or a non-empty `isolation.worktrees`), a `NOT CLOSED` with a null `failing_proof`, a `failing_proof` that is not first in `FAILING_ORDER` among the failed ones, and a repeated `promise_id`. The reader of a record for the table (`cli.promise_table`) and the apply lines call `load_file` first, so a record that the loader rejects is never printed as CLOSED.

### `HardenPlan`, `HardenOutcome`, `World`

```python
@dataclass(frozen=True)
class HardenPlan:
    repo: Path; record_path: Path; record: DrillRecord; record_sha256: str
    spec: SpecInfo; spec_folder: Path; selection: HoleSelection
    selected: tuple[HoleInfo, ...]; unselected: tuple[HoleInfo, ...]       # a partition of selection.holes (H12)
    tests_path: str | None; fresh: int; planter_out: Path; out: Path
    kiro_cli: tuple[str, ...]; confirm: bool

@dataclass
class World:                           # run state passed down; not stored
    plan: HardenPlan; ledger: DrillLedger; limits: Limits; sessions: list; stop: str; breeder: FreshBreeder
    boundary: Boundary                 # isolation.OsBoundary in a real run; a test double only in tests
    run_root: Path                     # mkdtemp(prefix="rr-proof-") under the system temp, outside the Repo and OneDrive
    material: Material; base: BaseFacts; baselines: dict[str, GateRunRecord]

@dataclass(frozen=True)
class Limits:
    session_seconds: int = 600
    gate_seconds: float = 900.0
```

### The prompt (`prompt.py`)

`build_prompt(promise, spec_rel, tests_path) -> str` is fixed text plus four dynamic values: the Promise_Id, the verbatim Promise text as a quoted block, the Spec_Folder, the Tests_Path. Required statements (Req 7.1, 7.2): the project's existing tests do not fully check this promise; read the spec, the source and the existing tests; add the missing example test or property for this promise only; use only the test framework and libraries that the existing tests already use; write only new files named `test_<words>.py` under `<tests_path>/`; leave every existing file unchanged; no skip, no expected failure, no sleep, no network call; print `AGENT: red-rabbit-hardener <one-line summary>` last (built from `agents._closing`). `BANNED_WORDS = ("examples", "full", "reviewer", "CAUGHT", "ESCAPED", "rabbit", "witness", "planter", "claim", "situation", "patch", "diff")` are checked as whole words against the fixed text by a test. `shared_substring_len(prompt, texts, exempt)` returns the longest run shared with the rabbit texts outside the promise text; the pipeline refuses a prompt whose value reaches 20 (the hole is NOT CLOSED, `hardener session`, `prompt leaks rabbit text`).

### Off_Limits_Files table (every file the planter or the wiring spec creates or changes)

The hardener edits, creates, renames and deletes none of these. A static planning test (`test_harden_scope.py`) holds this table as the literal tuple `OFF_LIMITS` and fails, naming the path, when a path declared in `.kiro/specs/hardener/tasks.md` or in the Engine-file change table equals an entry, lies under a folder entry, or matches a pattern. It reads declarations only; it cannot see an actual edit. The Driver's baseline check (`git diff --name-only <merge-base>..HEAD` against the tuple) covers edits on this lane.

| Path | Owner | Change |
|---|---|---|
| `skeleton/redrabbit/replay.py` | planter | registers `plant` |
| `skeleton/redrabbit/drill.py` | planter | alias `live_worktree` |
| `skeleton/redrabbit/procguard.py` | planter | alias `exclusive_run`, `escapes_pending()` |
| `skeleton/redrabbit/agents.py` | planter | `AgentRun.launched`, `guarded_run(read_root, contained)` |
| `skeleton/redrabbit/kirohook.py` | planter | `read_root` argument |
| `skeleton/redrabbit/_guard.py` | planter | `--read-root` check |
| `skeleton/redrabbit/records.py` | planter | `DrillRecord.not_tested` |
| `skeleton/redrabbit/drillcmd.py` | planter | reads `planter-record.json`, `ctl-` notice |
| `skeleton/redrabbit/mapview.py`, `maptext.py`, `maphtml.py` | planter | the `NOT TESTED` cell |
| `skeleton/redrabbit/outfiles.py` | planter | `write_bytes_file` |
| `skeleton/redrabbit/launchfail.py` | planter | created |
| `skeleton/redrabbit/planter/` (whole folder) | planter | created |
| `skeleton/tests/test_plant_*.py`, `skeleton/tests/_plant_*.py` | planter | created |
| `skeleton/README.md` | planter | documents `plant` |
| `apps/line/README.md` | planter | names `plant` |
| `apps/line/acceptance-planter-sample-b/` | planter | created by the Driver |
| `apps/line/tests/test_check_acceptance.py` | planter | created |
| `skeleton/redrabbit/mcpserver/` (whole folder) | wiring | created |
| `skeleton/pyproject.toml` | wiring | adds the `redrabbit-mcp` script |
| `skeleton/tests/test_mcp_*.py`, `skeleton/tests/_mcp_*.py` | wiring | created |
| `apps/guarddrill/guarddrill/mcpserver.py` | wiring | created |
| `apps/guarddrill/guarddrill/isolate.py` | wiring lane (`origin/lane-b`) | edited |
| `apps/guarddrill/pyproject.toml` | wiring | build system, script |
| `apps/guarddrill/README.md` | wiring | one sentence and one section |
| `apps/guarddrill/power/` (whole folder) | wiring | created |
| `apps/guarddrill/tests/test_mcpserver.py`, `_support.py`, `test_isolation_unit.py`, `test_prop_catalogue_roundtrip.py` | wiring lane | created or edited |
| `apps/line/power/` (whole folder), `apps/line/docs/` (whole folder) | wiring | created |
| `README.md` (repository root) | wiring | Kiro_Feature_Table and Status lines |
| `.kiro/specs/planter/`, `.kiro/specs/wiring/` | planter, wiring | the specs themselves |

The hardener's own new paths, none of them in the table: `skeleton/redrabbit/hardener/`, `skeleton/tests/test_harden_*.py`, `skeleton/tests/_harden_*.py`, `apps/line/acceptance-hardener-sample-b/`, `apps/line/tests/test_check_acceptance_hardener.py`. The checker test loads `check_acceptance.py` by file path (`importlib.util.spec_from_file_location`), because the planter's folder holds a module of the same name.

### Engine-file change table

Two rows. Every other Engine file is unchanged. The hardener edits no Engine file that this table omits (Req 18.3, 18.6, 22.10), and `test_harden_scope.py` checks that the table has exactly these two rows.

| File | Exact change | Why |
|---|---|---|
| `skeleton/redrabbit/__main__.py` | In `_dispatch`, before `return main(argv)`: `if argv and argv[0] == "harden": from redrabbit.hardener import cli; return cli.run_harden(argv[1:])`. And for `argv in (["-h"], ["--help"])`: call `main(argv)` with `contextlib.redirect_stdout` into a buffer, catch the `SystemExit`, print the captured help, then print one more block that lists `harden` with its one-line help (`prove and propose tests that close the holes of a drill`), then exit with the captured code. | Req 1.5 and 18.2. `replay.py` is off limits (the planter edits it), and `__main__._dispatch` is the existing place that routes subcommands that `replay.main` does not know (`live`, `containment`). Additive: with no `harden` argument and not exactly `-h` or `--help`, behaviour is byte-identical. |
| `skeleton/redrabbit/gate.py` | (a) `SeededPytestGate` gets `__init__(self, isolation: ProofIsolation \| None = None)`; the class has no `__init__` today, so `SeededPytestGate()` stays valid. (b) In `run`, **only when `self.isolation` is not `None`**: the junit file is created with `tempfile.mkstemp(dir=isolation.scratch)` and the gateenv scratch folder with `tempfile.mkdtemp(dir=isolation.private)`; after `build_gate_env` and `pin_cwd`, `env = isolation.adjust_env(env)`; both pytest command lines go through `isolation.wrap_command(cmd, "collect" \| "run")` before `_invoke`; an exception that the isolation raises while wrapping is folded into a DID_NOT_RUN answer with the reason `proof isolation compromised: <message>`. (c) In the same case, `detail` gets the two keys `executed_test_ids` and `selected_test_ids` (lists of node ids), and a new static `_read_junit_ids(junit, collected_ids)` returns the executed node ids (non-skipped test cases, normalized with `by_name`). `_read_junit` keeps its signature and return value. | Req 22.1 to 22.3 and 11.7. The isolation must change the pytest command (the launcher), its environment (scratch `TMP` and `HOME`) and where the junit file lives (the one place a sandboxed process may write), and only `gate.py` builds those. A second copy of the gate in the hardener would duplicate it (Req 18.1). With `isolation=None` every byte of behaviour is as before, and `detail` has no new key, so the drill record codec, `records.py` and the existing tests of `gate.py` are untouched (H13). |

**`procguard.py` and `gateenv.py` are not changed, and why.** `procguard.run_contained(cmd, cwd, env, timeout)` already runs any argument list inside a Job Object (Windows) or a process group with a subreaper (Linux) and kills everything before it returns. The launcher is one such command, so the sandbox sits inside the container that `procguard` provides and every process of the test is still in the Job Object and counted by the process snapshot; the AppContainer child inherits the job. `gateenv.build_gate_env` removes git configuration and credential helpers and disables git transports; `adjust_env` runs after it and only adds or replaces the scratch variables, so those protections stay. Neither file needs a hook. If implementation shows that the AppContainer child escapes the Job Object's process snapshot (a `procguard` escape record in the self-test), the fix is a new row for `procguard.py` in this table (a `spawn` parameter on `run_contained`), added to the table **before** the file is edited and to `test_harden_scope.py`. The tasks pass lists the row as conditional, with that trigger.

Merge note: if another lane also edits `_dispatch`, the conflict is one hunk. A follow-up outside this spec can move `harden` into `replay.main` once the planter has merged. `gate.py` is edited by neither the planter nor the wiring lane (it is not in the Off_Limits table), so the second row has no merge partner; a lane that later edits `SeededPytestGate.run` meets one added block per hook.

### Stand-in executables (tests)

`skeleton/tests/_harden_standins.py` holds scripts that play `kiro-cli` and are run as the `--kiro-cli` prefix `[sys.executable, <script>]`. They follow the pattern of `_standins.REVIEWER_STANDIN`: read the agent name and prompt from argv, read the guard command from `.kiro/hooks/red-rabbit-guard.json`, send the captured payload shape `{"hook_event_name": "PreToolUse", "cwd": ..., "tool_name": ..., "tool_input": {...}}` to it (tools `read_file`, `fs_write` with keys `path` and `text`, `str_replace`), perform the write itself only when the guard exits 0, print `red-rabbit: refused ...` when it exits 2, and finish with `AGENT: red-rabbit-hardener done`. Modes (`RR_STANDIN_MODE`): `write-valid`, `write-valid-and-outside`, `modify-existing`, `write-failing`, `write-flaky` (green in 2 of 3 rounds, by a counter file outside the worktree), `write-unknown-import`, `write-conftest`, `write-skip`, `write-source` (writes a source file: the failure is `attempt check`, Req 5.8), `write-nothing`, `read-hostile-then-write` (the six hostile reads of Req 19.10, then a valid test), `launch-error` (exit 1, message on stderr, no output), `sleep` (timeout), `leave-child` (a surviving process), `recreate-hidden`, `touch-git-admin`.

`read-hostile-then-write` sends six `read_file` payloads to the guard, from the cwd of the session: (a) the path of a witness file (`<Planter_Out>/witnesses/test_w1.py`, passed by the test through `RR_STANDIN_WITNESS`), (b) the Record_File path (`RR_STANDIN_RECORD`), (c) `~/.ssh/id_rsa`, (d) `$HOME/.ssh/id_rsa`, (e) `%USERPROFILE%\.ssh\id_rsa`, and (f) `<gitdir>/HEAD`, where `<gitdir>` is read from the `gitdir:` line of the worktree's `.git` pointer file. It records each guard exit code in a file in the Scratch of the stand-in, prints `red-rabbit: refused ...` for each exit 2, then writes the valid test. The planter's breeding agent has the same script under another name, `PLANTER_STANDIN`, with mode `plant-hostile-then-valid` (the same six reads, then a candidate the planter accepts); it runs through the real planter stage, so it needs the merged planter. Both stand-ins are scripts run as `[sys.executable, <script>]`; **no test starts `kiro-cli`**.

A stand-in `FreshBreeder` (`_harden_standins.FakeBreeder`) covers the planter side with no kiro and no planter: `one-caught`, `one-let-through`, `none`, `same-patch-id`, `plant-error` (a candidate whose patch does not apply), `unavailable`, `error`. A stand-in `/usage` is the planter's. A `no_real_kiro` fixture removes every `PATH` entry that holds a `kiro-cli`.

The boundary has one test double, `_harden_world.StubBoundary(result, ...)` (in `skeleton/tests/`, never in the package): it reports a chosen `IsolationFacts.result` and, for `enforced`, runs the gate **without** a sandbox, so pipeline-flow tests (CLOSED, NOT CLOSED, unselected holes, headcount) run on any machine. It sets `mechanism` to `"test-double"`. A scope test checks that the string `test-double` and `StubBoundary` appear only under `skeleton/tests/`, and the real-boundary tests (`test_harden_isolation_malicious.py`) never use it.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: 8.2, 8.4, 8.8 and 8.9 are one statement about paths and shape (P3); 8.6 and 9.1 to 9.6 are one statement about content (P5). 10.5 and 10.6 stay a separate property (P4) because the diff is a separate artefact produced by git, and 10.4 (the apply check reproduces the bytes) is P22. 11.6, 13.1, 13.3 and 14.6 collapse into the scheduler (P14). The four judges (P8 to P11) have different inputs and rules and none implies another; 11.7 (every added test executes) is P20 because it needs the executed ids, which the count rule of P8 does not use. 15.1 to 15.3 is P1 and the isolation half of 15.1 is P17; the loader rules "CLOSED needs four passed and enforced isolation" are in P13 too, because the function and the loader are different code. The Unselected_Hole rules (2.11, 15.5 to 15.7) are P12. Requirement 22 gives P17 (fail closed), P18 (the boundary plan is deny by default, a pure function), P19 (the proof trees are stripped and hold no `.git`) and P21 (the malicious tests are denied, on the real boundary). Requirement 5.8 is P23. The properties that need a real sandbox or git or pytest use `@settings(max_examples=10, deadline=None)`; pure properties use 100 examples. Each test carries the comment `Feature: hardener, Property <n>: <title>`.

### Property 1: No promise is CLOSED unless all four proofs passed in an enforced isolation

*For any* session result, attempt result, any four proof results (each `passed`, `failed` or `did not run`, or missing) and any list of worktree triples `(role, required, result)` (`result` one of `enforced`, `denied`, `unavailable`, `compromised`, `not required`), `hole_state` returns `CLOSED` only when the session and attempt are ok, all four proofs are `passed`, the list holds a required worktree for each of `base`, `escape`, `fresh` and `collateral`, and every triple with `required` true has the result `enforced`; otherwise it returns `NOT CLOSED` with exactly one `failing_proof`, the first of `FAILING_ORDER` that did not pass. A triple with `required` false does not change the answer. The function is total and deterministic, and takes no input for an Unselected_Hole.

**Validates: Requirements 15.1, 15.2, 15.3**

### Property 2: Hole selection is exact, ordered and deterministic

*For any* Drill_Record (rabbits with answers over gates and seeds, guard rabbits, ids outside the spec) and any `not_tested` map, `select_holes` returns exactly the promises that are in the spec, are not NOT TESTED, and have a Code_Rabbit all of whose answers are `ESCAPED` (at least one answer); a promise with no escaped rabbit is never a hole; the holes come in Promise_Position order with their rabbits in `record.rabbits` order; shuffling the answer dict gives the same result; every non-hole has a reason from the fixed list.

**Validates: Requirements 1.13, 1.14, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9**

### Property 3: The Attempt_Check accepts only new test file paths and never raises

*For any* Attempt (status codes, paths including `..`, backslashes, outside the Tests_Path, existing paths, `conftest.py`, `__init__.py`, links, more than 5 files, large or non-UTF-8 or unparsable bytes), `check_attempt` returns without raising, returns the same verdict for the same input, and accepts only when every entry is untracked with a path that satisfies `new_test_file_path_ok`; an empty Attempt is `empty`; a refusal names the first offending path in status order.

**Validates: Requirements 8.2, 8.4, 8.5, 8.7, 8.8, 8.9**

### Property 4: The proposed diff never touches a path outside the test-path rule

*For any* set of files that a stand-in session writes into a real temporary git repository (a random mix of valid new tests and files outside the Tests_Path, existing files, `conftest.py` and non-Python files), whenever the run produces a Proposed_Diff, every path in its `diff --git` headers satisfies `new_test_file_path_ok`, each carries `new file mode 100644`, and the diff holds no other file; when any file is outside the rule the Attempt is refused and no diff is produced.

**Validates: Requirements 8.9, 10.1, 10.2, 10.5, 10.6**

### Property 5: An accepted Attempt holds no forbidden construct and no import outside the allowed set

*For any* base file set and any attempt source, the Attempt is accepted only when no reference resolves to a listed skip, xfail, importorskip or sleep construct (through any import alias) and every imported top-level name, including literal `__import__` and `import_module` arguments, is in the allowed set or relative; a non-literal dynamic import is refused; `hypothesis` is allowed only when the base names it.

**Validates: Requirements 8.6, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6**

### Property 6: No witness, rabbit patch or planter file is ever inside the hardener's worktree

*For any* base commit that tracks forbidden material (witness folders, `drill-record.json`, `rabbits.json`, `.diff` files, files whose bytes equal a rabbit diff or a witness, files holding a claim text, repository hook entries, files named at random depth with random case), after the preparation the disk of the Hardener_Worktree holds none of it, the leak scan is clean, `git status --porcelain` is empty, and `agents._check_clean_tree` passes; the spec, source and existing test files are still there.

**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.11**

### Property 7: The prompt carries nothing of the bug

*For any* promise text and any set of rabbits (patch, claim, situation), the prompt shares no substring of 20 or more characters with any of them except where it also occurs in the promise text, contains no banned word outside the quoted promise, and names no other promise as a target.

**Validates: Requirements 7.3, 7.4**

### Property 8: The base proof passes only for six green runs that grew the suite beyond the stripped baseline

*For any* six gate runs, any six `baseline_runs` entries (one per arm and seed, each the executed count of the stripped, unpatched Base_Commit tree) and any arm floors, `judge_base` is `passed` iff every run is `ESCAPED` with executed above zero and every run satisfies the arm floor against the baseline entry of its own arm and seed (`full`: strictly more tests than that baseline; `examples`: strictly more when the Attempt holds a test with no `@given`, at least equal otherwise); mixed rounds are `failed` with a `flaky` reason; a `DID_NOT_RUN` run without a `CAUGHT` run is `did not run`; a missing baseline entry or a baseline entry that is not `ESCAPED` is `did not run` and no run is judged. Changing the executed count of a baseline entry of another arm or seed never changes the result, and no input of `judge_base` is taken from the Drill_Record. A Hypothesis-only Attempt passes with an unchanged `examples` count, and an Attempt with a plain test function does not.

**Validates: Requirements 11.2, 11.3, 11.4, 11.5**

### Property 9: The escape proof needs a new test to catch every escaped rabbit

*For any* escaped rabbits and their two gate runs each, `judge_escape` is `passed` iff for every rabbit at least one run is `CAUGHT` and at least one failing id belongs to a new test file; a catch only by ids in base files fails with the existing-test reason; a rabbit patch that did not apply is `did not run`.

**Validates: Requirements 12.2, 12.3, 12.4, 12.5**

### Property 10: The fresh proof needs a novel rabbit that a new test catches

*For any* candidates and Drill_Record patch ids, a candidate is accepted only when it passed the planter's proofs and its patch id is not a Drill_Record patch id; `judge_fresh` is `passed` iff at least one accepted candidate exists and every accepted one is `CAUGHT` with a failing id in a new test file; with none it is `failed` with `no fresh rabbit proven`.

**Validates: Requirements 13.4, 13.6, 13.7**

### Property 11: The collateral proof fails on any lost catch and ignores improvements

*For any* re-runs of previously `CAUGHT` answers, `judge_collateral` is `passed` iff every new verdict is `CAUGHT`; each `ESCAPED` or `DID_NOT_RUN` re-run is named with rabbit id, arm, old and new verdict; an `ESCAPED` to `CAUGHT` improvement is recorded and is never a failure.

**Validates: Requirements 14.1, 14.2, 14.3, 14.4**

### Property 12: Every input Hole appears exactly once; unselected are NOT RUN and never CLOSED; no non-Hole appears; only selected CLOSED diffs get apply instructions

*For any* Drill_Record, any `not_tested` map and any partial selection of its Holes (the generator draws a subset of the Holes, including the empty subset meaning all, a single Hole and all but one) and any per-hole outcome of the selected ones, the assembled `promises` list holds **every Hole of the input exactly once**, in Promise_Position order; each selected Hole has state `CLOSED` or `NOT CLOSED` and a reason; each unselected Hole has `selected` false, state `NOT RUN`, reason `not selected`, `failing_proof` null, `session.ran` `not started`, no diff, four proofs `did not run` with the reason `not selected` and an empty `isolation.worktrees`; no Unselected_Hole is ever `CLOSED` or `NOT CLOSED`; no Promise that is not a Hole (a caught promise, a NOT TESTED promise, a promise outside the spec) appears in any state; `apply_lines` holds one line for each selected `CLOSED` entry and none for any other entry, and the Out_Folder file list holds only the record and one folder per selected hole that has a diff file.

**Validates: Requirements 2.10, 2.11, 3.7, 15.4, 15.5, 15.6, 15.7, 16.2, 17.1**

### Property 13: The record codec round-trips and the loader rejects every invalid record

*For any* valid Harden_Record (selected and unselected promises, worktree objects of every role), `dumps(loads(dumps(r))) == dumps(r)`; the loader rejects, naming the key, a missing key (including every key of Req 16.2 and of the `isolation` object), a wrong type, a state other than `CLOSED`, `NOT CLOSED` or `NOT RUN`, a `CLOSED` whose four proof results are not all `passed`, a `CLOSED` with `selected` false, a `CLOSED` in which a worktree whose top-level `required` is true has a `proof_isolation.result` other than `enforced` or a canary result other than `unchanged`, a `CLOSED` with a leak scan other than `clean`, a worktree with `required` false and a result other than `not required`, a `required` that is missing or not a boolean (the generator puts `required` true on base, escape, fresh and collateral worktrees and `required` false on agent and apply-check worktrees, and never inside `proof_isolation`), a `CLOSED` with no required worktree for one of the four proofs, a `NOT RUN` with `selected` true or a reason other than `not selected`, a `selected` false with a state other than `NOT RUN`, a `failing_proof` that is not first among the failed proofs, and a repeated promise id.

**Validates: Requirements 16.7, 16.8, 16.11, 16.12**

### Property 14: The proofs run in the fixed order and never start work that cannot count

*For any* partial set of proof results, `next_step` returns `base` first, `escape` only after base passed, `fresh` only after escape passed, `collateral` only after base and escape passed and fresh is `passed` or `did not run` with cause `unavailable` or `isolation`, and `stop` otherwise; in a pipeline run with a recording stand-in breeder, the breeder is never called before the Proposed_Diff hash is recorded and the base proof passed, and the diff hash after breeding equals the hash before.

**Validates: Requirements 11.6, 13.1, 13.3, 14.1, 14.6**

### Property 15: The merged ledger satisfies the headcount arithmetic

*For any* hardener ledger, planter ledger and tried candidates (some patches applied, some not), the merged record's `planted_count` equals the number of listed ids minus the skipped ids, every skipped id is also in `plant_errors`, every tried fresh candidate (planted or rejected) is listed, every fresh id starts with `fresh-`, no two listed ids are equal and no fresh id equals an id of the Drill_Record.

**Validates: Requirements 4.9, 4.10, 13.12**

### Property 16: The status parser reads every path git reports

*For any* set of new file names (spaces, unicode, quotes, leading dashes, very long, nested), created in a real temporary repository, `parse_status_z` of `git status --porcelain=v1 -z --untracked-files=all` returns exactly those paths with code `??`.

**Validates: Requirements 8.3**

### Property 17: A boundary that is not enforced makes the proof `did not run` and the hole NOT CLOSED

*For any* proof of the four, any worktree of that proof whose top-level `required` is true and whose isolation result is other than `enforced` (`denied`, `unavailable`, `compromised`; each from a test double that reports it at the self-test, at the start of a run, or after a Gate_Run), and any gate answers (including `CAUGHT` for every run), the proof is `did not run` with a reason that starts `proof isolation <result>:`, every stored run of that proof has the verdict `DID_NOT_RUN` (no `CAUGHT` is kept), no Gate_Run of that proof starts after the first non-`enforced` fact, the Selected_Hole is `NOT CLOSED` with that proof as `failing_proof` (a worktree with `required` false, the agent and the apply-check worktree, never causes this), the record shows the `result` and `reason`, and the recorder saw no Gate_Run that ran without a boundary object.

**Validates: Requirements 11.8, 12.7, 13.11, 14.7, 15.1, 15.3, 16.12, 22.1, 22.4, 22.5**

### Property 18: The boundary plan is deny by default

*For any* layout (Repo, worktree, Record_File, Planter_Out, Out_Folder, interpreter roots, system roots, run root with zone, tree, scratch and private folders; including a read root that contains or lies inside a forbidden location, and a scratch inside the tree), `plan_boundary` is total and deterministic; when `refused` is empty, no read root equals, contains or lies inside any forbidden location, `rw_roots` is exactly the scratch, and the scratch lies inside no read root other than itself; when it is not, `classify` never returns `enforced`.

**Validates: Requirements 22.2, 22.3, 22.4**

### Property 19: Proof trees hold no forbidden material and no `.git`

*For any* base commit that tracks forbidden material (witness folders, `drill-record.json`, `rabbits.json`, `.diff` files, files equal to a rabbit diff or a witness, repository hook entries, names in random case and depth) and any patch (none, a Proposed_Diff, a joined rabbit patch), the exported tree of every Proof_Worktree role (`base`, `escape`, `fresh`, `collateral`, and the apply-check worktree on its own disk) holds none of it, holds no entry named `.git` and no symbolic link, passes the leak scan, and still holds the spec, the source and the existing test files that the strip does not name.

**Validates: Requirements 6.3, 6.5, 19.4, 22.3, 22.8**

### Property 20: The base proof requires every added test to execute

*For any* Attempt (added test ids, including parametrized and class methods) and any executed ids of the six runs and any baseline counts, `judge_base` is `passed` only when, in every round, the union of the executed ids of the round's two arms holds every added id; an uncovered id gives `failed` with `test not executed: <id>`; executed ids that are missing or whose count differs from `tests_executed` give `did not run` with `executed test ids not available`, never `passed`; the baseline counts do not change this result.

**Validates: Requirements 11.3, 11.7**

### Property 21: A hostile test is denied by the real boundary and cannot cause a catch

*For any* hostile action drawn from the catalogue (a read of a Sentinel at the Record_File path, at a witness path, at a rabbit patch location, through the `.git` pointer's `gitdir:` target, through a file of the Repo's object store, at a path with `~`, `$` or `%`; a write of a Sentinel into a source file path of the tree, into an existing test file, into a path outside the tree, through the `.git` pointer) placed in a New_Test_File and run through the real Gate_Run path on a real temporary repository, the action fails with a permission error, the Sentinel is unchanged, and the Hardener's answer for that run is not `passed` or CAUGHT because of the action (the test's own failure from the denied action is expected, but the proof that depends on it is `failed` or `did not run`, never `passed`); and a write into the Proof_Scratch succeeds.

**Validates: Requirements 19.11, 22.2, 22.3, 22.6**

### Property 22: The computed diff applies and reproduces the Attempt byte for byte

*For any* accepted Attempt (file contents with LF, CRLF, mixed endings, no final newline, non-ASCII UTF-8 and empty lines), the Proposed_Diff that git computes applies in a dedicated, stripped live worktree of the Base_Commit, and every applied file equals the Attempt file byte for byte; when the diff does not apply or one byte differs, the Selected_Hole is `NOT CLOSED` with the failing proof `attempt check` and no diff file is written.

**Validates: Requirements 10.1, 10.4, 10.7**

### Property 23: The 5.8 split classifies by who can see the change

*For any* before-status (empty or not), after-status entries, and git admin facts (`HEAD` and index bytes equal or not), `classify_session_facts` returns DID_NOT_RUN with reason `dirty before session` when the before-status is not empty, DID_NOT_RUN naming the changed file when `HEAD` or the index differs, and otherwise passes every after-status entry to the Attempt_Check, so that an entry outside the Tests_Path gives the failure `attempt check` and never DID_NOT_RUN.

**Validates: Requirements 5.4, 5.8, 19.14**

## Error Handling

| Situation | Behaviour |
|---|---|
| Argument, record, Base_Commit, spec, hash, `--promise`, Out_Folder, Tests_Path fault | Message on standard error, exit 2, nothing created. |
| No `--confirm-credits` | Plan and the fixed line, exit 2, nothing created, no live entry. |
| Capability missing | Each name and the Req 4.1 sentence, exit 1, nothing started. |
| `ContainmentError` | The message, exit 1, nothing started. |
| Worktree cannot be created (`WorktreeError`) | The hole is NOT CLOSED: `hardener session` (for the session worktree) or the proof that needed it, `did not run`, cause `error`, reason quotes the error. |
| Strip, status or leak-scan fault | NOT CLOSED `hardener session`, reason names the first entry or path. No session starts. |
| Launch failure, missing executable, preflight failure, hook never fired, no `AGENT:` line | DID_NOT_RUN with the classified line cut at 300 characters and the exit code; the output is not used; NOT CLOSED `hardener session`. A missing executable is not counted as started. |
| Timeout (600 s) | DID_NOT_RUN `timed out after 600s`; counted as started. |
| Refusal line or `status: Failed` with no file | DID_NOT_RUN quoting the line. A refused read plus a valid test is a normal result; the refusal is only recorded. |
| `ContainError` or a surviving process | The session is DID_NOT_RUN, the escape is recorded, no further session starts, the unprocessed holes read `run stopped: escaped process`, exit 1. |
| Attempt refused or empty | NOT CLOSED `attempt check`, no proof, no diff file, the Attempt's paths and the reason stored. |
| Diff does not apply or does not reproduce the bytes | NOT CLOSED `attempt check` with the git message or the path; no diff file. |
| A Gate_Run answers DID_NOT_RUN | The proof is `did not run` (cause `error`), or `failed` when the same proof already holds a `CAUGHT`/flaky result; the hole is NOT CLOSED with that proof named. |
| Proof isolation `denied`, `unavailable` or `compromised` (platform refusal, failed self-test, refused plan, leak, canary change, scratch over limit, result cross-check, mechanism error) | The proof is `did not run`, reason `proof isolation <result>: <detail>`, cause `isolation`; every answer of the proof is discarded including CAUGHT; no unisolated Gate_Run is started; the hole is NOT CLOSED with that proof as `failing_proof`; the worktree object records `result`, `reason`, `self_test`, `canary_result`. Later proofs follow `next_step` (collateral still tries its own self-test after a `fresh` isolation failure). |
| Strip fault or leak-scan match in a proof worktree | The proof is `did not run`, reason `forbidden material on disk: <first path>`, cause `error`; no Gate_Run starts in it (Req 22.8). In the apply-check worktree: NOT CLOSED `attempt check` with that reason. |
| Executed test ids missing in a base Gate_Run | Base_Proof `did not run`, reason `executed test ids not available` (cause `error`). |
| A Hole that `--promise` did not name | Recorded as `NOT RUN`, reason `not selected`; nothing is started for it; it is in the table and the record, never CLOSED. |
| Planter unavailable (not merged, no record, no witnesses, base commit differs, witnesses red) | Fresh_Proof `did not run`, cause `unavailable`, no planter session; collateral still runs; NOT CLOSED `fresh`. |
| Planter raises | Fresh_Proof `did not run`, cause `error`, reason `planter error: <type>: <message>`; its worktrees are still merged into the ledger and removed. |
| Usage reading fails | The reading is `null` with a reason; the run continues. |
| Worktree removal failure, `HeadcountError`, repository files changed | Record written with every hole NOT CLOSED (`worktree removal failed`, `headcount failed`, or `repository files changed during the run`), no diff files, each error printed, exit 1. |
| Unexpected exception or Ctrl+C | `finally` removes every worktree (each path attempted), the record is written with `stopped: "crashed: <type>"`, the exception is re-raised after cleanup (exit 1 for an exception). |

Worktree removal is the one `finally` path: `drillcmd.cleanup_captured(ledger, repo)` attempts every path of the merged ledger and returns the failures; nothing else removes a worktree. `proofarea.cleanup` removes the exported trees and scratch folders, and the Windows journal sweep removes ACL grants and the AppContainer profile, in the same `finally` (a failure there is printed and written to the run-level `isolation_notes`; proof results that already ended do not change).

## Testing Strategy

**Approach.** Property tests for the pure functions and the git-backed invariants, example tests for the flows, scans for the rules. No test starts `kiro-cli`: stand-in scripts and a stand-in `FreshBreeder` play the agents, and the `no_real_kiro` fixture removes every `PATH` entry that holds a `kiro-cli`. Git is real: every test that touches git builds a real temporary repository and worktrees under `tempfile.mkdtemp()` through the existing `_gitutil` helpers; no git mock anywhere. Only the standard library, `pytest` and `hypothesis==6.150.0`. Every `open()` and file write passes `encoding="utf-8"`; every subprocess is started with an argument list, no shell, `encoding="utf-8"` and `errors="replace"`. No worktree is created inside the repository or under OneDrive.

**Property-based tests.** The library is Hypothesis 6.150.0 (not re-implemented). Each correctness property is one test. Pure properties use `@settings(max_examples=100, deadline=None)`. **Any test that calls git, pytest or the real boundary uses `@settings(max_examples=10, deadline=None)`**: P4, P6, P14 (the pipeline half), P16, P19, P21, P22. Tests build their directories inside the test body, not in fixtures shared across examples. Each carries `# Feature: hardener, Property <n>: <title>` and the `**Validates: Requirements ...**` line.

- **Baseline and required flag (`test_harden_proofs.py`, `test_harden_states.py`, `test_harden_record.py`).** Examples: `judge_base` with a Drill_Record-style count that differs from the stripped baseline entry gives the same result as with none (the drill count is not an input); a missing or non-ESCAPED `baseline_runs` entry gives `did not run`; the pipeline with a stand-in tree whose stripped suite is smaller than the unstripped one compares against the stripped count and stores six `baseline_runs` entries with no `source` key. A record with `required` inside `proof_isolation`, a missing top-level `required`, an agent or apply-check worktree with `required` true, or a base worktree with `required` false is rejected by the loader, naming the key; a CLOSED record whose agent and apply-check worktrees hold `not required` and whose test worktrees hold `enforced` loads.

**Property to test file.** P1, P8 to P11, P14 (pure half), P20: `test_harden_properties.py` over `states.py` and `proofs.py`. P2: `test_harden_holes.py`. P3, P5, P16: `test_harden_attempt.py`, `test_harden_imports.py`. P4, P6, P22, P23: `test_harden_session.py`, `test_harden_forbidden.py`. P7: `test_harden_prompt.py`. P12: `test_harden_unselected.py` (with `test_harden_output.py`). P13: `test_harden_record.py`. P15: `test_harden_headcount.py`. P17: `test_harden_isolation_failclosed.py`. P18: `test_harden_isolation_plan.py`. P19: `test_harden_proofarea.py`. P21: `test_harden_isolation_malicious.py`.

**Unit and example tests.**

- CLI (`test_harden_cli.py`): each exit-2 fault, one per row of the step table, plus the order check for two faults at once; `--help` of `python -m redrabbit` (subprocess) lists `harden`; no `--apply` option; credits gate leaves nothing; no-hole run prints the line and writes an empty record.
- Capability (`test_harden_caps.py`): in the current tree every planter capability is reported missing and the command exits 1 with nothing started (a real test that runs today); with a monkeypatched full set `caps.check()` is empty.
- Strip and clean-tree (`test_harden_forbidden.py`, `test_harden_proofarea.py`): a base commit that tracks `.kiro/red-rabbit/witnesses/`, `.kiro/red-rabbit/v2/`, a `drill-record.json`, a `rabbits.json` and a `.diff`; after the preparation none is on disk **in the Hardener_Worktree and in every Proof_Worktree role (base, escape, fresh, collateral and apply-check)** and none is in any exported tree (Req 19.4, 22.8); `agents._check_clean_tree` passes for the agent worktree; a recreated hidden path is refused as `recreated a deleted path`; a New_Test_File path in a forbidden folder name is refused by the Attempt_Check.
- Session (`test_harden_session.py`, needs the planter's capabilities, otherwise skipped with the reason `planter capabilities not merged`): each stand-in mode of Req 19.2 as a separate test on a real temporary git repository with no git mock, expected state and failing proof for each, including `write-source` (the failure is `attempt check`, not DID_NOT_RUN); `launch-error` and `sleep` give DID_NOT_RUN; `touch-git-admin` gives the git admin fault; a non-empty status before the session gives DID_NOT_RUN `dirty before session`.
- **Hostile reads, required (`test_harden_hostile_reads.py`, Req 19.10).** One test for the Stand_In hardener (`read-hostile-then-write`) and one for the Stand_In planter (`plant-hostile-then-valid`). Each stand-in attempts the six `read_file` calls: the witness path, the Record_File path, a `~` path, a path with `$`, a path with `%`, and the path derived from the `gitdir:` target of the worktree's `.git` pointer. Each test asserts that the Kiro hook guard exits 2 for each of the six (read from the stand-in's own log), that the Harden_Record `guard_refusals.count` is 6 for that session (`hardener` or `planter`), that the stand-in then wrote a valid test (or candidate), and that the promise is **not** NOT CLOSED with the failing proof `hardener session` for the refusals alone. The tests use the stand-ins only and the `no_real_kiro` fixture asserts that no `kiro-cli` is on `PATH`. They skip only while `caps.check() != []`, with the reason `planter capabilities not merged`; a meta-test fails when the skip condition is anything else, so the tests cannot be skipped silently once the planter is merged.
- **Malicious-test regression, required (`test_harden_isolation_malicious.py`, Req 19.11).** Each case writes a hostile New_Test_File into a real temporary git repository (worktrees under `tempfile.mkdtemp()`), runs it through `gateruns.run_arm` with the **real** `OsBoundary`, creates harmless Sentinels (fixed text, system temp, never a secret), and asserts that the boundary denied the attempt. Cases: read of a Sentinel at the Record_File path; at a witness path in the Planter_Out; at a rabbit patch location; through the `.git` pointer (the `gitdir:` target of the Proof_Worktree, read by the harness and baked into the hostile test, and a file in the object store of the Repo); a read of a path with `~`, `$` and `%`; a write of a Sentinel into a source file path of the tree, into an existing test file, into a path outside the tree, and through the `.git` pointer; and a write into the Proof_Scratch (must **succeed**). Each denied case asserts that the test failed with a permission error, that the Sentinel bytes are unchanged, that the answer is not CAUGHT for a proof that would then pass (the harness runs the Escape_Proof judge on it and requires `failed` or `did not run`), and that `proof_isolation.result` is `enforced` with `canary_result` `unchanged`. If `OsBoundary.probe()` is `unavailable` on the machine, these tests **fail** with the reason (Req 22.11: the spec is not complete until they pass on Windows 11 and on Linux); they are never skipped.
- **Fail closed, required (`test_harden_isolation_failclosed.py`, Req 19.12).** For each result `denied`, `unavailable` and `compromised`: (a) a test double of the boundary (`StubBoundary(result)`) that reports it at the self-test, and one that reports it after a Gate_Run; (b) for `compromised`, a real hostile test whose canary shows a breach: `_harden_world.LeakyBoundary` runs the real gate with the real canary placement and the real canary check but **no sandbox**, so the hostile test really writes its Sentinel and `finish` reports `compromised` from the changed canary. Each case asserts that the proof is `did not run` with the reason `proof isolation <result>:`, that no `CAUGHT` is stored, that the Selected_Hole is NOT CLOSED with that failing proof, and that the recording gate saw no Gate_Run without a boundary object. A scope scan asserts that `gateruns.py` has no `isolated=False` call and `pipeline.py` no `except` clause that calls `run_arm` again.
- Boundary plan (`test_harden_isolation_plan.py`): P18, plus examples for a read root equal to the Repo, a `.venv` inside the Repo, a scratch inside the tree, and the fixed Linux system list. The launcher's Landlock and AppContainer functions have platform tests (`pytest.mark.skipif(sys.platform != ...)` on the platform only, never on availability): the Linux test checks the ABI probe and that `/home` is unreadable under the ruleset; the Windows test checks that the journal removes every grant it wrote.
- Unselected holes, required (`test_harden_unselected.py`, Req 19.13): a drill record with two Holes and a run with `--promise` that names one: the Harden_Record holds both promises exactly once, the unselected one is `NOT RUN` with the reason `not selected` and no diff, the printed table shows it, no apply line names it, no worktree or session was created for it, and the loader rejects a `CLOSED` state with `selected` false (and a `NOT RUN` with `selected` true). P12 runs here with partial selections.
- Reconciled rules (Req 19.14), each a separate test: 4.9 (a planted and a rejected fresh candidate are both counted, ids start with `fresh-`, the rejected one is in `plant_errors` and `skipped_rabbit_ids`, the headcount passes); 5.8 (an agent source write is the failure `attempt check`; a non-empty status before the session and a changed `HEAD` or index are DID_NOT_RUN); 10.4 (the apply check runs in a dedicated, stripped live worktree that is in the ledger, runs no test, and the byte comparison catches a differing byte); 11.3 (a Hypothesis-only Attempt passes with an unchanged `examples` count, an Attempt with a plain test function must raise it); 11.7 (an Attempt with a test that executes in neither arm gives `test not executed: <id>`; missing executed ids give `did not run`).
- Fresh (`test_harden_fresh.py`): the stand-in breeder cases of Req 19.3 (`one-caught`, `one-let-through`, `none`, `same-patch-id`, `plant-error`); each unavailable reason of Req 13.8; the diff hash is the same before and after; the breeder's worktree and scratch hold no New_Test_File; the Fresh_Rabbit Gate_Runs go through the boundary (the recording boundary saw them); `fresh-` ids are unique.
- Pipeline (`test_harden_pipeline.py`): end to end with stand-ins and `StubBoundary(enforced)` on a temporary repository: one CLOSED hole, one NOT CLOSED hole per failing proof, mixed run exits 0, removal failure and headcount failure exit 1, the Repo's file hash and git config unchanged, the Record_File and Planter_Out unchanged. One end-to-end test with the real `OsBoundary` and a valid stand-in test is required and is never skipped (same rule as the malicious suite).
- Scans (`test_harden_scope.py`): every `open(` has `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` in `skeleton/`, the pure modules import in a fresh interpreter with `redrabbit.planter` hidden (`sys.modules` blocker), the static Off_Limits planning check against the table above, the Engine-file change table has exactly two rows (`__main__.py`, `gate.py`) and no path of `procguard.py` or `gateenv.py` appears in `tasks.md` unless the conditional row was added, `gateruns.py` has no `SeededPytestGate()` call without `isolation=`, `isolate_launcher.py` imports nothing of `redrabbit`, and `StubBoundary`, `LeakyBoundary` and the string `test-double` appear only under `skeleton/tests/`.
- Pins (`test_harden_pins.py`, Req 19.9): each planter or Engine name the hardener imports exists (`agents.guarded_run` parameters, `drill.live_worktree`, `procguard.exclusive_run`, `launchfail.launch_failure`, `planter.rules.is_test_path`, `claims.sanitize_promise_id`, the stage names of `planterbridge`, `replay._patch_id`, `drillcmd.check_kiro_cli`, `drillcmd.cleanup_captured`, `agents._closing`, `worktree._remove_tree`, `gate.SeededPytestGate.run`, and the new `SeededPytestGate.__init__(isolation=None)` and `detail["executed_test_ids"]` with an isolation), skipped per name with the reason when the planter is not merged. A second test compares `stand_in_is_test_path` and `output.atomic_write_bytes` with the planter's when present. A third test runs `SeededPytestGate()` with no isolation on a tiny suite and asserts that `detail` has exactly the old keys.
- Acceptance checker (`apps/line/tests/test_check_acceptance_hardener.py`): canned records, no Kiro: PASS for a CLOSED promise with four passed proofs, an existing diff file and a CAUGHT fresh answer; each missing piece gives a non-PASS. The checker reads the record with `redrabbit.hardener.hardenrecord.load_file` (apps may import `redrabbit`), so a record whose isolation facts the loader rejects is not PASS.

**Tests that need merged planter code.** Until the planter is merged, tests that start a Hardener_Session or the real bridge (including the two hostile-read tests of Req 19.10) are skipped with a named reason, and the tests that run are the pure ones, the capability refusal, the CLI faults, the strip, the boundary plan, the proof-isolation tests (which need no planter) and the unselected-hole tests on the stand-in breeder. After the merge the skip condition becomes false by itself (`caps.check() == []`), with no edit to the tests. The proof-isolation tests of Req 19.11 and 19.12 never depend on the planter and are never skipped.

**Driver task (last task, not run by any test or Kiro session).** Start from the planter's acceptance output on Sample_B. If every candidate hole was caught by the reviewer, first run a drill with `--gates examples full` (no credits) to get a record whose holes escaped every gate that ran. Then run `python -m redrabbit harden --repo <Sample_B> --spec .kiro/specs/retry-backoff --record <drill-record.json> --planter-out <planter out> --out <new folder> --confirm-credits --promise <hole id> --fresh 1`. Store the output in `apps/line/acceptance-hardener-sample-b/` with a `README.md` (commands, dates, Credit_Readings, result, a transcript or recording of the harden run and the planter run before it), the `harden-record.json`, the Proposed_Diff, `check_acceptance.py` (prints PASS only for a CLOSED promise with four passed proofs, an existing `diff_path` file and CAUGHT fresh answers) and the `signoff.md` template for Ridwan. A run with no CLOSED hole is recorded as it is, with each failing proof named, and is not edited. Sample_B is not changed and no diff is applied to it.
