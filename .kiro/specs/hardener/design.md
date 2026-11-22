# Design Document

## Overview

The hardener adds one subcommand, `python -m redrabbit harden`. It reads a finished drill (`drill-record.json`), picks the holes (promises whose rabbits escaped every gate that ran), and for each hole it runs one Kiro agent, the hardener, in a stripped throwaway worktree. The agent may add new test files under the project's tests folder and nothing else. It never sees a witness, a rabbit diff, a claim, a situation or a planter file. Red Rabbit then proves the result with four proofs (base green three times, the escaped rabbit now caught, a fresh rabbit bred by the planter caught, no earlier catch lost). A promise is CLOSED only when all four pass. The user applies the proposed diff by hand. Nothing in the Repo is written.

Almost everything exists. The hardener adds orchestration, one pure hole selector, one pure Attempt_Check (paths, shape, forbidden constructs, library rule), pure proof judges, a pure state function, a record codec, a forbidden-material strip with a leak scan, a session runner, and one adapter (`planterbridge.py`) that is the only file that touches the planter's stage functions. New code lives in `skeleton/redrabbit/hardener/`. One Engine file gets an edit (`__main__.py`, see "Engine-file change table").

### Decisions on the points the requirements phase left open

| # | Point | Decision | Reason |
|---|---|---|---|
| H1 | Off_Limits_Files and Engine edits (Req 18.3) | Two fixed tables below. The Engine-file change table has **one row**: `skeleton/redrabbit/__main__.py`. | `replay.py` is edited by the planter, so `harden` cannot be registered there. `__main__._dispatch` already routes `live` and `containment` and is edited by neither other lane. |
| H2 | Requirement 5.8 attempt check versus status comparison | **Split by who can see the change.** The status comparison shrinks to two platform facts: the before-status must be empty (setup fault) and the worktree's own git admin files (`HEAD`, `index`) must be byte-identical after the session. Everything `git status` shows after the session **is** the Attempt and is judged by the Attempt_Check only. See "The 5.8 split". | `git status` never shows a change inside `.git`, and every status entry outside the Tests_Path is a decision of the model, not a platform fault. Making it DID_NOT_RUN would hide a real "the model tried to write source" as a launch problem, which Req 5.4 forbids. |
| H3 | `--apply` | **No option.** The printed `git -C <Repo> apply <diff>` line is the step. | Req 17.3. The demo proof is the machine-proved CLOSED plus the computed diff plus the fresh rabbit caught. Applying a test to a user's repository is the user's decision, and an apply path would need its own containment and rollback story. |
| H4 | Promise map cell state | **No new state.** No renderer, no `records.py` field, no drill record write. | Req 17.2. A map cell is derived from rabbit answers. A closed hole has no rabbit answer of its own. After the user applies the diff, a new `drill` shows the escaped rabbit CAUGHT, which is the map's own proof. |
| H5 | Requirement 11.3 on the `examples` arm | A **new Hypothesis-only test is not executed by the `examples` arm** (`gate.py` runs `-m "not hypothesis"`, and Hypothesis marks every `@given` test). So "executed above baseline for each arm" is read as "for each arm that must run a new test": the `full` arm always, the `examples` arm only when the Attempt holds at least one test function with no `@given`. Decided by AST in `attempt.py` (`arms_that_must_grow`). | Without this a property-style test could never close a hole, although the prompt asks for "example test or property". The check is stricter than a plain count on every arm that can run the test. |
| H6 | Requirement 11.3 baseline source | The baseline answer of the same arm and seed from the Drill_Record. A drill ran seed 0 by default, so when the key is missing the hardener runs that arm once on the unpatched Base_Commit (cached per arm), stores it under `proofs.base.baseline_runs`, and compares with it. | The executed count does not depend on the seed. Needing seeds 1 and 2 in the record would make every default drill unusable. |
| H7 | Requirement 4.9 "every Fresh_Rabbit" | The Headcount_Record lists **every candidate whose patch was tried in a worktree** (planted or not), not only the accepted Fresh_Rabbits. | The planter's proof planted rejected candidates too. `planted_count` counts them, and the headcount compares it with the listed ids. Listing only Fresh_Rabbits makes the count mismatch. |
| H8 | Rabbit id collision between runs | Fresh candidates enter the hardener ledger with the id prefix `fresh-` (for example `fresh-p1-AC-1-r1`). | The planter numbers `p<position>-<id>-r<k>` again, and the Drill_Record already holds `p1-AC-1-r1`. One merged record needs unique ids. |
| H9 | Requirement 10.4 apply check | Done in a **dedicated live worktree** that applies the Proposed_Diff through `live_worktree(..., patch=diff)` and then compares the bytes of each applied file with the Attempt bytes. No separate `git apply --check` call. | `live_worktree` applies with `git apply`, so a refusal is the same refusal. The byte compare adds a line-ending check at the same cost. |
| H10 | Exit code when the run was stopped | `stopped` set (escaped process, removal failure, repository files changed) gives exit 1. Requirement 4.13 (exit 0) holds for a run that completed. | A stopped run did not finish its holes. |

### Research summary

| Finding | Source | Consequence |
|---|---|---|
| `guarded_run` calls `_check_clean_tree` for the agent named `red-rabbit-hardener`: `git status --porcelain` empty and `HEAD^{tree}` equal to the base tree. | `agents.py` (`_check_clean_tree`, `guarded_run`) | The strip must leave `git status` empty. |
| **Probe, git, this machine, 2026:** in a linked worktree, after `rmtree .kiro/red-rabbit` and `unlink drill-record.json`, `git status --porcelain` listed ` D` for each. After `git update-index --skip-worktree -- <those paths>` the status was empty and the real `agents._check_clean_tree(worktree, base)` returned without error. A new `tests/test_new.py` then showed as `?? tests/test_new.py` and a **recreated hidden file did not show at all**. `git add --intent-to-add` plus `git diff <base> -- tests` gave a clean `new file mode 100644` diff. `git worktree remove --force` succeeded and the main repository stayed clean (the index of a linked worktree is its own). | The skip-worktree way works with `agents.py` unchanged (confirms Req 6.4). It has one blind spot: a recreated hidden path. `session.py` closes it by testing every hidden path with `os.path.lexists` after the session. |
| `agents.guarded_run` in this tree has no `read_root`, no `contained`, `AgentRun` has no `launched`, `drill` only has `_live_worktree`, `procguard` only `_exclusive_run` and `take_escapes`, there is no `launchfail.py`, no `planter/` package. All of these are added by the planter lane. | `agents.py`, `drill.py`, `procguard.py`, `skeleton/redrabbit/` listing | The capability check (Req 4.1) refuses a live run today. Pure modules and the capability refusal are testable now. Tests that start a Hardener_Session skip with a named reason until the planter is merged (see "Testing Strategy"). |
| `gate.SeededPytestGate.run(worktree, arm, seed, timeout)` is the one pytest call. It returns a `GateAnswer` with `detail` keys `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids`. Exit 0 with executed > 0 is `ESCAPED`, exit 1 is `CAUGHT`, anything else `DID_NOT_RUN`. The `examples` arm adds `-m "not hypothesis"`. | `gate.py` (`verdict_for`, `SeededPytestGate.run`) | Gate_Runs call it directly inside a hardener-owned `live_worktree`. H5 follows from the marker. |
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

For H selected holes, E escaped rabbits per hole, F fresh rabbits per hole (`--fresh`), C re-run catches: sessions `2H` (one hardener, one planter breeding). Worktrees per hole: 1 session, 1 apply check, 6 base, 2 per escaped rabbit, 2 per fresh rabbit, one per collateral re-run, plus the planter's own. Sample B at one hole: about 1 + 1 + 6 + 2 + 2 + 8 = 20 worktrees and 20 pytest runs, plus the planter's. Credits: two sessions per hole and two usage readings. Everything runs one at a time because of the Turn.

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
    U1 --> LOOP["per hole, in promise order: run_hole"]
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
    S5 --> S6["apply check in a live worktree + byte compare"]
    S6 -->|"fails"| NC2
    S6 --> P1["Proof 1 base: 3 rounds x 2 arms"]
    P1 -->|"failed / did not run"| NC3["NOT CLOSED: base"]
    P1 --> P2["Proof 2 escape: per escaped rabbit"]
    P2 -->|"failed / did not run"| NC4["NOT CLOSED: escape"]
    P2 --> P3["Proof 3 fresh: fix diff sha, planter breeds, new tests catch it"]
    P3 --> P4{"fresh passed, or did not run for an unavailable reason?"}
    P3 -->|"failed or did not run (error)"| NC5["NOT CLOSED: fresh"]
    P4 --> P5["Proof 4 collateral: re-run every earlier catch"]
    P5 --> ST["state function: CLOSED only if all four passed"]
```

The scheduler is one pure function (`proofs.next_step`) so the order in the diagrams is a tested property (P14), not a convention.

## Module map (new modules only)

Package path: `skeleton/redrabbit/hardener/`. It never imports from `apps/`. Only `planterbridge.py` and `caps.py` import planter names, and only inside functions.

```
skeleton/redrabbit/hardener/
  __init__.py        # docstring only; imports nothing
  holes.py           # select_holes, is_escaped, HoleSelection (pure)
  attempt.py         # Attempt, parse_status_z, check_attempt, new_test_file_path_ok, check_diff_paths, arms_that_must_grow (pure)
  imports.py         # allowed_imports, scan_imports, find_forbidden_constructs (pure, ast)
  states.py          # ProofResult, HoleFacts, hole_state, next_step (pure)
  proofs.py          # judge_base, judge_escape, judge_fresh, judge_collateral, accept_fresh (pure); belongs_to_new_file (pure)
  prompt.py          # build_prompt, shared_substring_len, BANNED_WORDS (pure)
  forbidden.py       # forbidden_paths (pure), delete_forbidden, hide_deleted, leak_scan (file system + git update-index)
  session.py         # run_session: worktree, strip, guarded_run, Attempt reading, diff
  gateruns.py        # run_arm: live worktree + SeededPytestGate().run; GateRunRecord
  fresh.py           # FreshBreeder protocol, FreshRequest, FreshResult, unavailable(...) checks
  planterbridge.py   # the only adapter to planter stage functions and usage (imports at call time)
  caps.py            # capability check (inspect-based, imports nothing from the planter at module load)
  headcountrec.py    # merge_ledgers, build_headcount_record
  hardenrecord.py    # dataclasses, dumps, loads, load_file, validate (codec and loader)
  output.py          # write_out_folder, atomic_write_bytes, promise_folder_name
  pipeline.py        # run(plan, breeder, limits) -> HardenOutcome
  cli.py             # argparse, prepare, plan_text, promise_table, run_harden
  README.md
skeleton/tests/
  _harden_standins.py  _harden_world.py
  test_harden_holes.py  test_harden_attempt.py  test_harden_imports.py  test_harden_states.py
  test_harden_proofs.py  test_harden_prompt.py  test_harden_forbidden.py  test_harden_session.py
  test_harden_gateruns.py  test_harden_fresh.py  test_harden_caps.py  test_harden_headcount.py
  test_harden_record.py  test_harden_output.py  test_harden_cli.py  test_harden_pipeline.py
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
| 5 | `--promise` duplicates; `holes.select_holes(...)`; each named id must be a Hole, else the message of Req 1.13 with the reason from `HoleSelection.status`. | exit 2 |
| 6 | Out_Folder: exists non-empty or not a folder; resolved (with links) equals or lies inside the Repo; equals or lies inside the Planter_Out. Uses `os.path.realpath` and `guardscratch.path_within`. | exit 2 |
| 6b | No hole selected: print `NO_HOLES_LINE`, write an empty-promises Harden_Record (`tests_path` derived if possible, else `null`), start nothing, exit 0. | exit 0 |
| 7 | Tests_Path: top-level tree `tests`, else `test`, in the Base_Commit (`git ls-tree -d --name-only <base>`). | exit 2 naming both |
| 8 | No `--confirm-credits`: print `plan_text` and `CREDITS_LINE`; nothing created. | exit 2 |
| 9 | `caps.check()` | exit 1, each missing name and the sentence of Req 4.1 |
| 10 | `containment.verify(repo)` | exit 1, the error text |
| 11 | `pipeline.run(plan, breeder=planterbridge.PlanterBreeder(plan))` | see below |

Exit codes: **0** the run completed (any mix of CLOSED and NOT CLOSED) or no holes; **1** capability missing, containment error, a removal failure, a headcount error, a changed repository, a stopped run (escaped process) or an unexpected error (the record is still written, with `stopped`); **2** every input fault and a missing `--confirm-credits`.

`plan_text` names the Repo, `base_commit[:12]`, the Spec_Folder, the Record_File, the Selected_Hole ids, the Tests_Path, `--fresh`, the Planter_Out, the `--kiro-cli` prefix, and `at most <2 x holes> Kiro sessions`, plus `2 Credit_Readings` as separate from the sessions.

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

Preparation, in order, inside `drill.live_worktree(repo, base, entry_id, None, ledger)`:

1. `git ls-files -z` of the worktree gives the tracked set. `forbidden_paths` returns every tracked path that matches, compared with `casefold` and `\` read as `/`: lies under `.kiro/red-rabbit/` or `.kiro/hooks/`; file name in `FORBIDDEN_FILE_NAMES` or ends in `.diff`; any directory component in `FORBIDDEN_DIR_NAMES`; equals or lies under an `extra_paths` entry.
2. Delete those files from the disk (clear a read-only bit first; folders emptied this way are removed with `worktree._remove_tree`). Nothing is copied or linked in (Req 6.11).
3. `hide_deleted` writes the NUL-separated path list to `git update-index --skip-worktree -z --stdin` (argument list, `encoding="utf-8"`, `errors="replace"`, the list goes as bytes on stdin).
4. `git status --porcelain=v1 -z --untracked-files=all` must be empty. Anything else is a setup fault: reason `worktree not clean after the strip: <first entry>`.
5. `leak_scan` walks the disk (skips the top-level `.git` entry, never follows links) and flags a file when its name or a folder name is forbidden, when the sha256 of the whole file is in `Material.digests`, or when its text (UTF-8 with `errors="replace"`, files up to 2 MB) contains a needle of at least `MIN_NEEDLE` characters. Needles shorter than 20 characters match only a whole-file equal. A hit stops the hole: no session, NOT CLOSED, failing proof `hardener session`, reason `forbidden material on disk: <first path>` (Req 6.5).

Known false positive, accepted and written to `isolation_notes`: a production package named `witnesses`, `rejected` or `controls` is deleted from the agent's view only. The proofs run in other, unstripped worktrees.

`isolation_notes` fixed text (Req 6.9): "Forbidden material (witnesses, rabbit diffs and manifests, drill, planter and harden records, repository hooks) is deleted from the disk of each hardener worktree and hidden from git status with skip-worktree, then a leak scan checks the disk. Reads outside the worktree are refused by the Kiro hook (--read-root), which Kiro treats as no block if the hook cannot start. Not covered: the worktree's .git entry links to the Repo; witness-like text inside a file with an unlisted name; example code inside docstrings of source files; what the model learned in training. On kiro-cli 3.5.0 (22 Nov 2026) a read_file of a ~ path outside the worktree succeeded before the read check existed."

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

So Req 5.8's comparison of two status outputs is replaced by "before is empty" plus "after is the Attempt". The same fact is never judged twice, and a model that writes source is never reported as a launch problem.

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
    arms_that_must_grow: tuple[str, ...]  # ("full",) or ("examples", "full")

def parse_status_z(data: bytes) -> list[StatusEntry]               # pure; never raises
def new_test_file_path_ok(path: str, base: BaseFacts, is_test_path: Callable[[str], bool]) -> bool
def check_attempt(attempt: Attempt, base: BaseFacts,
                  is_test_path: Callable[[str], bool] | None = None) -> AttemptVerdict   # pure, total
def check_diff_paths(diff_text: str, base: BaseFacts, is_test_path=None) -> str | None      # None when fine
def arms_that_must_grow(files: Mapping[str, bytes]) -> tuple[str, ...]
def allowed_imports(base_py: Mapping[str, bytes], requirement_texts: Sequence[str]) -> frozenset[str]
def find_forbidden_constructs(source: str) -> tuple[int, str] | None     # (line, construct)
def find_bad_imports(source: str, allowed: frozenset[str]) -> tuple[int, str] | None
```

`is_test_path` is injectable so the pure modules import and test without the planter (Req 18.5). When it is `None`, `check_attempt` imports `redrabbit.planter.rules.is_test_path` at call time. Pure tests inject `_harden_world.stand_in_is_test_path`, a pinned copy of the rule in the test folder, and a pin test compares it with the planter's when the planter is importable.

`new_test_file_path_ok(path)` is true only when **all** hold: the path is POSIX with no `\`, no `..`, no `.` and no empty component and no control character; it starts with `<tests_path>/`; `is_test_path(path)`; the file name matches `^test_[A-Za-z0-9_]+\.py$`; `path.casefold()` is not in `base_paths` and no Base_Commit path lies under it. Symbolic links and non-regular files are refused by `check_attempt` from `AttemptFile`.

`check_attempt` order, first fault wins, walking `entries` in status order:

1. No entry: `empty = True`, reason `no test written`.
2. Per entry: code must be `??`; `orig_path` must be `None`; the path must pass `new_test_file_path_ok`; the file must be regular, not a link, readable; the name must not be `conftest.py` or `__init__.py`; the extension `.py`. A synthetic `H` entry is refused with `recreated a deleted path`.
3. Per file: UTF-8, at most 65,536 bytes, `ast.parse` succeeds, at least one top-level `def test_*` or `class Test*`. More than 5 files refuses the whole Attempt (reason names the count).
4. Per file: `find_forbidden_constructs`. It builds an alias map from the file's imports (`import time as t`, `from pytest import mark, skip`, `from time import sleep`) and rejects any reference (call, decorator or bare attribute, so `marks=pytest.mark.skip` is caught) that resolves to `pytest.mark.skip`, `pytest.mark.skipif`, `pytest.mark.xfail`, `pytest.skip`, `pytest.xfail`, `pytest.importorskip`, `unittest.skip` or `time.sleep`.
5. Per file: `find_bad_imports`. Top-level name of every `import` and `from ... import` that is not in `allowed_imports`; relative imports (`level > 0`) count as the project's own package; `__import__(x)`, `importlib.import_module(x)` and `import_module(x)` (when imported from `importlib`) need a string literal `x` in the allowed set, and a non-literal is refused with file and line.

`allowed_imports` is the union of `sys.stdlib_module_names`, `pytest`, the project's own top-level names (first component of every Base_Commit `.py` path, the stem of root files, and for paths under `src/` the second component), every top-level name imported by a Base_Commit `.py` file (files over 1 MB or that fail `ast.parse` are skipped and counted in the record), and `hypothesis` only when a `requirements*.txt` or `pyproject.toml` of the Base_Commit names it (case-insensitive word match) or a Base_Commit file imports it.

`arms_that_must_grow(files)`: `("examples", "full")` when at least one top-level test function or `Test*` method in an accepted file has no decorator that resolves to `hypothesis.given`; else `("full",)`.

`check_diff_paths(diff_text, ...)` parses `diff --git a/<p> b/<p>` headers (same two tokens, no quoting), requires a `new file mode 100644` line for each, and applies `new_test_file_path_ok` to `<p>`. A diff with any other header kind (rename, copy, delete, mode change, binary) is refused. It is the check behind Req 10.2, 10.5 and 10.6.

### The proposed diff (`session.py`, `output.py`)

Inside the session worktree, after `check_attempt` accepted: `git add --intent-to-add -- <new_files>` (argument list), then `git -c core.autocrlf=false diff --no-color --no-ext-diff --no-textconv <base_commit> -- <new_files>` with standard output redirected into a file opened `"wb"` and read back with `open(..., "rb")`, so carriage returns survive (the planter does the same for the same reason). Standard error is captured with `encoding="utf-8", errors="replace"`. A non-zero exit, an empty diff, or a `check_diff_paths` refusal gives NOT CLOSED `attempt check`. The agent never writes a diff.

Apply check (H9): a dedicated `live_worktree(repo, base, id, patch=diff_text, ledger)`. `PatchApplyError` gives NOT CLOSED `attempt check` with the git message. Then each new file's bytes on disk are compared with the Attempt bytes; a difference gives `diff does not reproduce <path>`.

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

def run_arm(world, label: str, patch_text: str | None, arm: str, seed: int) -> GateRunRecord
```

The exact call:

```python
with drill.live_worktree(repo, base_commit, entry_id(label, arm, seed), patch_text, ledger) as h:
    answer = SeededPytestGate().run(h.path, arm, seed, GATE_TIMEOUT_SECONDS)
# after the context: if h.removal_error: answer = drill.did_not_run(arm, "worktree removal not confirmed: ...", **kept)
# PatchApplyError: ledger.plant_errors[label] = str(exc); answer = drill.did_not_run(arm, "patch did not apply: ...")
# WorktreeError:   answer = drill.did_not_run(arm, "worktree could not be created: ...")
```

`entry_id` is `hard-<label[:40]>-<arm>-<seed>-<8 hex>` with every character outside `A-Za-z0-9._-` replaced. `ContainError` inside the gate is already folded into a DID_NOT_RUN answer by `SeededPytestGate.run`. The hardener never calls `PYTEST_GATES[arm].baseline`, `run_gate_with_baseline` or `run_all_gates`: the baseline is the Drill_Record's.

### The four proofs and their order (`proofs.py`, `states.py`)

| # | Proof | Worktree content | Exact gate calls | Judge |
|---|---|---|---|---|
| 0 | apply check | Proposed_Diff | none | (H9) |
| 1 | Base | Proposed_Diff | `run_arm(..., diff, arm, seed)` for `seed` in 0, 1, 2 and `arm` in `examples`, `full`: 6 calls, always all six unless the run is stopped. Missing baselines: `run_arm(..., None, arm, 0)` once per arm. | `judge_base` |
| 2 | Escape | Proposed_Diff + rabbit patch (one joined patch) | for each Escaped_Rabbit: `examples` and `full`, seed 0 | `judge_escape` |
| 3 | Fresh | planter worktrees without the diff; then Proposed_Diff + fresh patch | planter stage; for each Fresh_Rabbit: `examples` and `full`, seed 0 | `judge_fresh` |
| 4 | Collateral | Proposed_Diff + rabbit patch | for each `(rabbit, arm, seed)` of the Drill_Record with arm in `examples`, `full` and verdict `CAUGHT`: that arm and seed | `judge_collateral` |

```python
@dataclass(frozen=True)
class ProofResult:
    result: Literal["passed", "failed", "did not run"]
    reason: str
    cause: Literal["", "cascade", "unavailable", "error"] = ""   # only for "did not run"
    runs: tuple[GateRunRecord, ...] = ()

def judge_base(runs: Sequence[GateRunRecord], baselines: Mapping[str, int],
               must_grow: Sequence[str]) -> ProofResult
def judge_escape(per_rabbit: Mapping[str, Sequence[GateRunRecord]], new_files: Sequence[str]) -> ProofResult
def judge_fresh(fresh: Sequence[FreshOutcome], new_files: Sequence[str]) -> ProofResult
def judge_collateral(reruns: Sequence[Rerun]) -> ProofResult
def accept_fresh(patch_id: str, drill_patch_ids: Collection[str]) -> bool
def belongs_to_new_file(test_id: str, new_files: Sequence[str]) -> bool
```

- `judge_base` passes only when all 6 runs are `ESCAPED` with `tests_executed >= 1`, and for each arm in `must_grow` the executed count of **every** run of that arm is greater than `baselines[arm]`. A mix of passing and failing rounds is `failed` with `flaky: <failing rounds>` (Req 11.5). A `CAUGHT` run is `failed`; a `DID_NOT_RUN` run with no `CAUGHT` is `did not run` (cause `error`).
- `judge_escape` passes for a rabbit only when at least one of its two runs is `CAUGHT` and one failing id satisfies `belongs_to_new_file`. A CAUGHT answer whose ids all lie in Base_Commit files fails with `caught by an existing test, not by a new one`. A patch that does not apply is `did not run`, cause `error`.
- `belongs_to_new_file(test_id, new_files)`: a node id `path::name` matches when `path` is in `new_files`; a dotted id `pkg.mod.name` (the form `SeededPytestGate._read_junit` falls back to) matches when `path` without `.py`, with `/` read as `.`, is a prefix followed by `.`.
- `judge_fresh` passes only when at least one accepted Fresh_Rabbit exists, every one is `CAUGHT` by the Tests_Gate (at least one of its two runs) and every CAUGHT run has a failing id in a new file. `accept_fresh` is the pure novelty test (patch id not among the Drill_Record's patch ids, Req 13.4).
- `judge_collateral` passes only when every re-run is `CAUGHT`. `ESCAPED` or `DID_NOT_RUN` fails and names rabbit id, arm, old verdict, new verdict. An improvement is not a failure and is recorded.

The scheduler:

```python
def next_step(done: Mapping[str, ProofResult]) -> Literal["base", "escape", "fresh", "collateral", "stop"]
```

`base` first. `escape` only when base passed. `fresh` only when escape passed. `collateral` only when base and escape passed and fresh is `passed`, or fresh is `did not run` with cause `unavailable` (the Req 13.8 reasons and a red planter base, Req 14.6). Any other state is `stop`; the proofs not run are recorded `did not run` with cause `cascade` and a reason that names the proof that stopped the run.

### The state function (`states.py`)

```python
FAILING_ORDER = ("hardener session", "attempt check", "base", "escape", "fresh", "collateral")

@dataclass(frozen=True)
class HoleFacts:
    session: Literal["ok", "failed"]; session_reason: str
    attempt: Literal["ok", "refused", "not reached"]; attempt_reason: str
    proofs: Mapping[str, ProofResult]     # keys base, escape, fresh, collateral; may be missing

def hole_state(f: HoleFacts) -> tuple[str, str | None, str]     # ("CLOSED" | "NOT CLOSED", failing_proof | None, reason)
```

Total and pure. `CLOSED` only when the session is `ok`, the attempt is `ok` and the four proofs are present and `passed`. Otherwise the first entry of `FAILING_ORDER` that did not pass is the single `failing_proof`.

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

@dataclass(frozen=True)
class FreshResult:
    available: bool
    unavailable_reason: str            # "planter not merged" | "no witnesses at <path>" | "planter record base commit differs" | "witnesses red on the base commit" | ""
    error: str                         # "" or "planter error: <type>: <message>"
    candidates: tuple[FreshCandidate, ...]
    sessions_started: int
    escapes: tuple[str, ...]
    stopped: str

class FreshBreeder(Protocol):
    def breed(self, req: FreshRequest) -> FreshResult
```

`PlanterBreeder.breed` in `planterbridge.py`:

1. **Availability** (Req 13.8), in order: `importlib.util.find_spec("redrabbit.planter.pipeline")` is not `None`, else `planter not merged`; `planter_out/planter-record.json` and `planter_out/witnesses/` exist, else `no witnesses at <planter_out>`; `plantrecord.loads(text).run.base_commit == base_commit`, else `planter record base commit differs`. Any of them: `available = False`, no session started.
2. Load every `witnesses/test_w<position>.py` and `card_w<position>.json` into the planter's witness set (the record's `witnesses` entries name them). A hole whose own witness file is missing is `no witnesses at <path>`.
3. Build the planter's `PlantPlan` and `RunContext` (repo, base commit, spec, the hole's promise as the only selected promise, `per_promise = count`, `kiro_cli`, a private `mkdtemp` scratch store, `Limits()`), with the witnesses preloaded as Valid_Witnesses. The context carries a **private** `DrillLedger`.
4. Run `stage_combined(ctx)` once per run (cached). A red base commit is `available = True`, `unavailable_reason = "witnesses red on the base commit"`, which the scheduler treats as `unavailable`.
5. Run `stage_planter(ctx, promise)`. It runs the planter session (stripped worktree, test paths deleted, so no hardener test can be there), the slot, claim, quote, diff, history and duplicate checks, and `run_proof` for each candidate. The Proposed_Diff is never given to it (Req 13.2).
6. Read back: every candidate whose patch was tried (planter's ledger `worktree_paths` and `plant_errors`) becomes a `FreshCandidate`; `accepted` is the planter's rabbit verdict and `accept_fresh(patch_id, drill_patch_ids)`.
7. Merge: `headcountrec.merge_ledgers(hardener_ledger, planter_ledger, prefix="fresh-")`.
8. Any exception other than `KeyboardInterrupt`: `error = "planter error: <type>: <message>"`, partial candidates kept, the ledger merged anyway so the headcount still sees every worktree.

Everything is called through names that the pin test (Req 19.9) checks: `planter.pipeline.RunContext`, `Limits`, `stage_combined`, `stage_planter`, `planter.plan.PlantPlan`, `planter.plantrecord.loads`, `planter.usage.read_usage`, `credits_used`, `planter.rules.is_test_path`, `planter.claims.sanitize_promise_id`. The first task that touches this file reads the merged planter and records each signature in `test_harden_pins.py`; until then, the stand-in `FreshBreeder` of the tests is the only implementation that runs.

**If the planter is not merged.** `caps.check()` already refuses the live run (exit 1, nothing started). The Fresh_Proof branches stay for the cases the check cannot see: a hole whose Planter_Out has no record or witnesses (sample B's hand-written rabbits), a base-commit mismatch, and an import that fails after the check. In each the Fresh_Proof is `did not run`, cause `unavailable`, no planter session starts, the hole is NOT CLOSED with failing proof `fresh`, and the Collateral_Proof still runs (Req 13.8, 14.6).

The diff is fixed before breeding: `diff_sha256` is recorded after the apply check and again after the breeder returns; a difference makes the Fresh_Proof `failed` with `proposed diff changed during breeding` (Req 13.3). The Fresh_Rabbit Gate_Runs then use `proposed + fresh.patch`.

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

`rabbits` holds one `CodeRabbit` per distinct id whose patch was tried in a worktree: the Drill_Record's own `CodeRabbit` objects for Escaped_Rabbits and collateral re-runs (status `planted`), and a `CodeRabbit` with the prefixed id for each tried fresh candidate (`patch_id = replay._patch_id(patch)`). `planted_count = len(ledger.planted_ids)`. `skipped_rabbit_ids` is the tried ids that are not in `planted_ids` (built here, as the planter does). `plant_errors`, `worktree_paths`, `commands`, `baseline_answers` come from the ledger. `answers = {}`, `reviewer_answers_present = False`, `criteria` from the spec. The record goes through `drill_record_from_dict(drill_record_to_dict(r))` before `run_headcount`, so the stored-record validation applies.

### Output (`output.py`) and the record codec (`hardenrecord.py`)

```python
def promise_folder_name(position: int, promise_id: str) -> str         # "p<position>-<sanitized id>"
def atomic_write_bytes(path: Path, data: bytes) -> None                  # temp file in the same folder, os.replace
def write_out_folder(out: Path, record: HardenRecord, diffs: Mapping[str, bytes]) -> list[Path]
```

Write order: each `p<n>-<id>/proposed-tests.diff`, then `harden-record.json` last (through `outfiles.write_text_file`: UTF-8, no BOM, LF, atomic). The Out_Folder is created at the first write. `atomic_write_bytes` is the one small duplicate of the planter's `outfiles.write_bytes_file`: the hardener's pure modules must not need the planter, and the planter lane owns `outfiles.py`. A pin test checks that the two agree when the planter is merged.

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
| `isolation_notes` | the fixed text above |
| `stopped` | `null` or why the run stopped (`escaped process`, `worktree removal failed`, `repository files changed during the run`, `crashed: <type>`) |
| `promises` | one object per Selected_Hole, in Promise_Position order |

`promises[]` (the keys of Req 16.2, plus one: `isolation`, which Req 6.9 requires and 16.2 does not list):

| Key | Content |
|---|---|
| `promise_id`, `promise_position` | as the parser returned them |
| `escaped_rabbit_ids` | ids in `record.rabbits` order |
| `session` | `{ran: true or false or "not started", reason, launched, duration_seconds, launch_args (prompt replaced by "sha256:<hex>"), prompt_sha256, prompt_length, prompt_text, exit_code, output_excerpt (at most 2000 characters)}` |
| `isolation` | `{deleted_count, deleted_first_200, leak_scan: {result: "clean" or "found" or "not run", first_match}, hidden_count}` |
| `files_written` | accepted New_Test_File paths (`[]` when refused) |
| `attempt` | `{accepted, reason, paths}`; `paths` is every path of the Attempt |
| `diff_path`, `diff` | repo-independent relative path `p<n>-<id>/proposed-tests.diff` or `null`; `diff` is `{sha256, bytes, files}` or `null` |
| `proofs` | `{base, escape, fresh, collateral}`, each `{result, reason, cause, runs}`; `base` also has `baseline_runs` and `must_grow`; `escape` has `rabbits: [{rabbit_id, passed, reason, runs}]`; `collateral` has `reruns: [{rabbit_id, arm, seed, old_verdict, new_verdict}]` |
| `fresh_rabbits` | `[{rabbit_id (prefixed), planter_rabbit_id, patch_id, bug_shape, quote, diff, accepted, reject_stage, runs}]`; `diff` is the Fresh_Rabbit's own patch text. Witness text never appears. |
| `guard_refusals` | `{count, first}` (first 5 lines, each cut at 300) |
| `state`, `failing_proof`, `reason` | `"CLOSED"` or `"NOT CLOSED"`; `null` or one of the six names; text |

A `GateRunRecord` is `{arm, seed, label, verdict, exit_code, tests_executed, failing_test_ids, reason}`.

The loader (`validate`) rejects with a message that names the key: a missing key, a wrong type, a `state` other than the two, a `CLOSED` whose four proof results are not all `passed`, a `NOT CLOSED` with a null `failing_proof`, a `failing_proof` that is not first in `FAILING_ORDER` among the failed ones, and a repeated `promise_id`.

### `HardenPlan`, `HardenOutcome`, `World`

```python
@dataclass(frozen=True)
class HardenPlan:
    repo: Path; record_path: Path; record: DrillRecord; record_sha256: str
    spec: SpecInfo; spec_folder: Path; selection: HoleSelection; selected: tuple[HoleInfo, ...]
    tests_path: str | None; fresh: int; planter_out: Path; out: Path
    kiro_cli: tuple[str, ...]; confirm: bool

@dataclass
class World:                           # run state passed down; not stored
    plan: HardenPlan; ledger: DrillLedger; limits: Limits; sessions: list; stop: str; breeder: FreshBreeder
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

One row. Every other Engine file is unchanged.

| File | Exact change | Why |
|---|---|---|
| `skeleton/redrabbit/__main__.py` | In `_dispatch`, before `return main(argv)`: `if argv and argv[0] == "harden": from redrabbit.hardener import cli; return cli.run_harden(argv[1:])`. And for `argv in (["-h"], ["--help"])`: call `main(argv)` with `contextlib.redirect_stdout` into a buffer, catch the `SystemExit`, print the captured help, then print one more block that lists `harden` with its one-line help (`prove and propose tests that close the holes of a drill`), then exit with the captured code. | Req 1.5 and 18.2. `replay.py` is off limits (the planter edits it), and `__main__._dispatch` is the existing place that routes subcommands that `replay.main` does not know (`live`, `containment`). Additive: with no `harden` argument and not exactly `-h` or `--help`, behaviour is byte-identical. |

Merge note: if another lane also edits `_dispatch`, the conflict is one hunk. A follow-up outside this spec can move `harden` into `replay.main` once the planter has merged.

### Stand-in executables (tests)

`skeleton/tests/_harden_standins.py` holds scripts that play `kiro-cli` and are run as the `--kiro-cli` prefix `[sys.executable, <script>]`. They follow the pattern of `_standins.REVIEWER_STANDIN`: read the agent name and prompt from argv, read the guard command from `.kiro/hooks/red-rabbit-guard.json`, send the captured payload shape `{"hook_event_name": "PreToolUse", "cwd": ..., "tool_name": ..., "tool_input": {...}}` to it (tools `read_file`, `fs_write` with keys `path` and `text`, `str_replace`), perform the write itself only when the guard exits 0, print `red-rabbit: refused ...` when it exits 2, and finish with `AGENT: red-rabbit-hardener done`. Modes (`RR_STANDIN_MODE`): `write-valid`, `write-valid-and-outside`, `modify-existing`, `write-failing`, `write-flaky` (green in 2 of 3 rounds, by a counter file outside the worktree), `write-unknown-import`, `write-conftest`, `write-skip`, `write-nothing`, `read-witness-then-write`, `launch-error` (exit 1, message on stderr, no output), `sleep` (timeout), `leave-child` (a surviving process), `recreate-hidden`, `touch-git-admin`.

A stand-in `FreshBreeder` (`_harden_standins.FakeBreeder`) covers the planter side with no kiro: `one-caught`, `one-let-through`, `none`, `same-patch-id`, `unavailable`, `error`. A stand-in `/usage` is the planter's. No test starts `kiro-cli`; a `no_real_kiro` fixture removes every `PATH` entry that holds one.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: 8.2, 8.4, 8.8 and 8.9 are one statement about paths and shape (P3); 8.6 and 9.1 to 9.6 are one statement about content (P5). 10.5 and 10.6 stay a separate property (P4) because the diff is a separate artefact produced by git, and it is the property the task names as (b). 11.6, 13.1, 13.3 and 14.6 collapse into the scheduler (P14). The four judges (P8 to P11) have different inputs and rules and none implies another. 15.1 to 15.3 is P1; the loader rule "CLOSED needs four passed" is in P13 too, because the function and the loader are different code. Properties that call git or pytest use `@settings(max_examples=10, deadline=None)`; pure properties use 100 examples. Each test carries the comment `Feature: hardener, Property <n>: <title>`.

### Property 1: No promise is CLOSED unless all four proofs passed

*For any* session result, attempt result and any four proof results (each `passed`, `failed` or `did not run`, or missing), `hole_state` returns `CLOSED` only when the session and attempt are ok and all four proofs are `passed`; otherwise it returns `NOT CLOSED` with exactly one `failing_proof`, the first of `FAILING_ORDER` that did not pass. The function is total and deterministic.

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

### Property 8: The base proof passes only for six green runs that grew the suite

*For any* six gate runs, baselines and must-grow arms, `judge_base` is `passed` iff every run is `ESCAPED` with executed above zero and, for every arm in `must_grow`, every run of that arm executed more tests than the baseline; mixed rounds are `failed` with a `flaky` reason; a `DID_NOT_RUN` run without a `CAUGHT` run is `did not run`.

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

### Property 12: Every selected hole appears once in the record, and nothing else appears as hardened

*For any* selection of holes and any per-hole outcomes, the assembled `promises` list holds each selected hole exactly once in position order with state `CLOSED` or `NOT CLOSED` and a reason, holds no promise that was not selected, and the Out_Folder file list holds only the record and one folder per hole with a diff.

**Validates: Requirements 2.10, 15.5, 16.2, 17.1**

### Property 13: The record codec round-trips and the loader rejects every invalid record

*For any* valid Harden_Record, `dumps(loads(dumps(r))) == dumps(r)`; the loader rejects, naming the key, a missing key, a wrong type, a state other than the two, a `CLOSED` whose four proof results are not all `passed`, a `failing_proof` that is not first among the failed proofs, and a repeated promise id.

**Validates: Requirements 16.7, 16.8**

### Property 14: The proofs run in the fixed order and never start work that cannot count

*For any* partial set of proof results, `next_step` returns `base` first, `escape` only after base passed, `fresh` only after escape passed, `collateral` only after base and escape passed and fresh is `passed` or `did not run` with cause `unavailable`, and `stop` otherwise; in a pipeline run with a recording stand-in breeder, the breeder is never called before the Proposed_Diff hash is recorded and the base proof passed, and the diff hash after breeding equals the hash before.

**Validates: Requirements 11.6, 13.1, 13.3, 14.1, 14.6**

### Property 15: The merged ledger satisfies the headcount arithmetic

*For any* hardener ledger, planter ledger and tried candidates (some patches applied, some not), the merged record's `planted_count` equals the number of listed ids minus the skipped ids, every skipped id is also in `plant_errors` or has no applied worktree, and no two listed ids are equal.

**Validates: Requirements 4.9, 4.10**

### Property 16: The status parser reads every path git reports

*For any* set of new file names (spaces, unicode, quotes, leading dashes, very long, nested), created in a real temporary repository, `parse_status_z` of `git status --porcelain=v1 -z --untracked-files=all` returns exactly those paths with code `??`.

**Validates: Requirements 8.3**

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
| Planter unavailable (not merged, no record, no witnesses, base commit differs, witnesses red) | Fresh_Proof `did not run`, cause `unavailable`, no planter session; collateral still runs; NOT CLOSED `fresh`. |
| Planter raises | Fresh_Proof `did not run`, cause `error`, reason `planter error: <type>: <message>`; its worktrees are still merged into the ledger and removed. |
| Usage reading fails | The reading is `null` with a reason; the run continues. |
| Worktree removal failure, `HeadcountError`, repository files changed | Record written with every hole NOT CLOSED (`worktree removal failed`, `headcount failed`, or `repository files changed during the run`), no diff files, each error printed, exit 1. |
| Unexpected exception or Ctrl+C | `finally` removes every worktree (each path attempted), the record is written with `stopped: "crashed: <type>"`, the exception is re-raised after cleanup (exit 1 for an exception). |

Worktree removal is the one `finally` path: `drillcmd.cleanup_captured(ledger, repo)` attempts every path of the merged ledger and returns the failures; nothing else removes a worktree.

## Testing Strategy

**Approach.** Property tests for the pure functions and the git-backed invariants, example tests for the flows, scans for the rules. No test starts `kiro-cli`: stand-in scripts and a stand-in `FreshBreeder` play the agents, and the `no_real_kiro` fixture removes every `PATH` entry that holds a `kiro-cli`. Git is real: every test that touches git builds a real temporary repository and worktrees under `tempfile.mkdtemp()` through the existing `_gitutil` helpers; no git mock anywhere. Only the standard library, `pytest` and `hypothesis==6.150.0`. Every `open()` and file write passes `encoding="utf-8"`; every subprocess is started with an argument list, no shell, `encoding="utf-8"` and `errors="replace"`. No worktree is created inside the repository or under OneDrive.

**Property-based tests.** The library is Hypothesis 6.150.0 (not re-implemented). Each correctness property is one test. Pure properties use `@settings(max_examples=100, deadline=None)`. **Any test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`**: P4, P6, P14 (the pipeline half), P16. Tests build their directories inside the test body, not in fixtures shared across examples. Each carries `# Feature: hardener, Property <n>: <title>` and the `**Validates: Requirements ...**` line.

**Property to test file.** P1, P8 to P11, P14 (pure half): `test_harden_properties.py` over `states.py` and `proofs.py`. P2: `test_harden_holes.py`. P3, P5, P16: `test_harden_attempt.py`, `test_harden_imports.py`. P4, P6: `test_harden_session.py`, `test_harden_forbidden.py`. P7: `test_harden_prompt.py`. P12, P13: `test_harden_record.py`, `test_harden_output.py`. P15: `test_harden_headcount.py`.

**Unit and example tests.**

- CLI (`test_harden_cli.py`): each exit-2 fault, one per row of the step table, plus the order check for two faults at once; `--help` of `python -m redrabbit` (subprocess) lists `harden`; no `--apply` option; credits gate leaves nothing; no-hole run prints the line and writes an empty record.
- Capability (`test_harden_caps.py`): in the current tree every planter capability is reported missing and the command exits 1 with nothing started (a real test that runs today); with a monkeypatched full set `caps.check()` is empty.
- Strip and clean-tree (`test_harden_forbidden.py`): a base commit that tracks `.kiro/red-rabbit/witnesses/`, `.kiro/red-rabbit/v2/`, a `drill-record.json`, a `rabbits.json` and a `.diff`; after the preparation none is on disk, `agents._check_clean_tree` passes (Req 19.4), a recreated hidden path is refused as `recreated a deleted path`.
- Session (`test_harden_session.py`, needs the planter's capabilities, otherwise skipped with the reason `planter capabilities not merged`): each stand-in mode of Req 19.2 as a separate test, expected state and failing proof for each; the read-witness mode checks that the guard refusal is recorded in `guard_refusals` and the session still counts as written; `launch-error` and `sleep` give DID_NOT_RUN; `touch-git-admin` gives the git admin fault.
- Fresh (`test_harden_fresh.py`): the four stand-in breeder cases of Req 19.3; each unavailable reason of Req 13.8; the diff hash is the same before and after; the breeder's worktree and scratch hold no New_Test_File.
- Pipeline (`test_harden_pipeline.py`): end to end with stand-ins on a temporary repository: one CLOSED hole, one NOT CLOSED hole per failing proof, mixed run exits 0, removal failure and headcount failure exit 1, the Repo's file hash and git config unchanged, the Record_File and Planter_Out unchanged.
- Scans (`test_harden_scope.py`): every `open(` has `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` in `skeleton/`, the pure modules import in a fresh interpreter with `redrabbit.planter` hidden (`sys.modules` blocker), the static Off_Limits planning check against the table above, and the Engine-file change table has exactly one row.
- Pins (`test_harden_pins.py`, Req 19.9): each planter or Engine name the hardener imports exists (`agents.guarded_run` parameters, `drill.live_worktree`, `procguard.exclusive_run`, `launchfail.launch_failure`, `planter.rules.is_test_path`, `claims.sanitize_promise_id`, the stage names of `planterbridge`, `replay._patch_id`, `drillcmd.check_kiro_cli`, `drillcmd.cleanup_captured`, `agents._closing`, `worktree._remove_tree`, `gate.SeededPytestGate.run`), skipped per name with the reason when the planter is not merged. A second test compares `stand_in_is_test_path` and `output.atomic_write_bytes` with the planter's when present.
- Acceptance checker (`apps/line/tests/test_check_acceptance_hardener.py`): canned records, no Kiro: PASS for a CLOSED promise with four passed proofs, an existing diff file and a CAUGHT fresh answer; each missing piece gives a non-PASS.

**Tests that need merged planter code.** Until the planter is merged, tests that start a Hardener_Session or the real bridge are skipped with a named reason, and the tests that run are the pure ones, the capability refusal, the CLI faults and the strip. After the merge the skip condition becomes false by itself (`caps.check() == []`), with no edit to the tests.

**Driver task (last task, not run by any test or Kiro session).** Start from the planter's acceptance output on Sample_B. If every candidate hole was caught by the reviewer, first run a drill with `--gates examples full` (no credits) to get a record whose holes escaped every gate that ran. Then run `python -m redrabbit harden --repo <Sample_B> --spec .kiro/specs/retry-backoff --record <drill-record.json> --planter-out <planter out> --out <new folder> --confirm-credits --promise <hole id> --fresh 1`. Store the output in `apps/line/acceptance-hardener-sample-b/` with a `README.md` (commands, dates, Credit_Readings, result, a transcript or recording of the harden run and the planter run before it), the `harden-record.json`, the Proposed_Diff, `check_acceptance.py` (prints PASS only for a CLOSED promise with four passed proofs, an existing `diff_path` file and CAUGHT fresh answers) and the `signoff.md` template for Ridwan. A run with no CLOSED hole is recorded as it is, with each failing proof named, and is not edited. Sample_B is not changed and no diff is applied to it.
