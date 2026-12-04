# Design Document

## Overview

The hardener adds one subcommand, `python -m redrabbit harden`. It reads a finished drill (`drill-record.json`), picks the holes (promises whose rabbits escaped every gate that ran), and for each hole it runs one Kiro agent, the hardener, in a stripped throwaway worktree. The agent may add new test files under the project's tests folder and nothing else. It never sees a witness, a rabbit diff, a claim, a situation or a planter file. Red Rabbit then proves the result with four proofs (base green three times, the escaped rabbit now caught, a fresh rabbit bred by the planter caught, no earlier catch lost). A promise is CLOSED only when all four pass. The user applies the proposed diff by hand. Nothing in the Repo is written.

Every proof runs agent-authored Python, so every Gate_Run that executes a New_Test_File runs inside a **proof isolation boundary** (Requirement 22): a read-only exported copy of the tree with no `.git`, a scratch-only writable area, and an operating-system sandbox (Landlock on Linux, an AppContainer on Windows 11). If the boundary is denied, unavailable or compromised the proof is `did not run`, never `passed`, and the promise is NOT CLOSED. Every Hole of the input record appears exactly once in the record; a Hole that `--promise` did not select is `NOT RUN`.

Almost everything exists. The hardener adds orchestration, one pure hole selector, one pure Attempt_Check (paths, shape, forbidden constructs, library rule, import-time allowlist), a judge-owned pytest collection plugin with a pure identity check (H14), pure proof judges, a pure state function, a record codec, a forbidden-material strip with a leak scan, a session runner, the proof-isolation modules, and one adapter (`planterbridge.py`) that is the only file that touches the planter's stage functions. New code lives in `skeleton/redrabbit/hardener/`. Two Engine files get an edit (`__main__.py` and `gate.py`, see "Engine-file change table").

### Design decisions (the requirements decide the rest)

The requirements are normative. This table holds only the choices that the requirements leave to the design, and the reading of the few places where two requirements meet.

| # | Point | Decision | Reason |
|---|---|---|---|
| H1 | Off_Limits_Files and Engine edits (Req 18.3, 18.6, 22.10) | Two fixed tables below. The Engine-file change table has **two rows**: `skeleton/redrabbit/__main__.py` (registers `harden`) and `skeleton/redrabbit/gate.py` (an optional `isolation` argument for `SeededPytestGate` and the executed test ids in `detail`). `procguard.py` and `gateenv.py` are **not** changed (see H11). | `replay.py` is edited by the planter, so `harden` cannot be registered there. `__main__._dispatch` already routes `live` and `containment` and is edited by neither other lane. `gate.py` is edited by neither other lane (it is not in the Off_Limits table). The isolation has to change the pytest command, its environment and the place of the junit file, and only `gate.py` builds those. A hardener-side copy of the gate would duplicate it, which Req 18.1 forbids. |
| H2 | Requirement 5.8 attempt check versus status comparison | **Implement 5.8 as the requirements word it, split by who can see the change.** `session.py` answers DID_NOT_RUN only for the before-status that is not empty and for a changed `HEAD` or index file of the worktree's git directory. Every entry of the after-status goes to the Attempt_Check, so a source write is the failure `attempt check` and never a launch fault. See "The 5.8 split". | `git status` never shows a change inside `.git`, and every status entry outside the Tests_Path is a decision of the model, not a platform fault. Making it DID_NOT_RUN would hide a real "the model tried to write source" as a launch problem, which Req 5.4 forbids. |
| H3 | `--apply` | **No option.** The printed `git -C <Repo> apply <diff>` line is the step. | Req 17.3. The demo proof is the machine-proved CLOSED plus the computed diff plus the fresh rabbit caught. Applying a test to a user's repository is the user's decision, and an apply path would need its own containment and rollback story. |
| H4 | Promise map cell state | **No new state.** No renderer, no `records.py` field, no drill record write. | Req 17.2. A map cell is derived from rabbit answers. A closed hole has no rabbit answer of its own. After the user applies the diff, a new `drill` shows the escaped rabbit CAUGHT, which is the map's own proof. |
| H5 | Requirement 11.3 (exact condition) and 11.7 (every added test executes) | **11.3 as worded.** For the `full` arm every Gate_Run's `tests_executed` is greater than the stripped baseline of the same arm and seed (H6). For the `examples` arm it is greater than that stripped baseline when the Attempt holds at least one test function or method with no `@given` decorator, and at least equal to it otherwise (the `examples` arm runs `-m "not hypothesis"`, so a Hypothesis-only test does not raise its count). **Decided from the seal (H14):** `examples` is `above` when the seal holds a test whose agreed `@given` status is false, and `equal` only when every sealed test has the agreed status true. With no seal there is no floor: the Attempt was refused or the Base_Proof did not start, and `equal` is never a default. (Replaced by H14: the first version decided the floor by AST in `attempt.py` alone.) **11.7 as worded, strongest form (H14).** The tests that the Attempt added are the sealed tests, and the record's `added_test_ids` is the seal's node ids. The **source of the executed evidence** is the per-id Gate_Runs: in every round, each sealed id runs alone, as its own child pytest process, in each arm that selects it (a test whose agreed `@given` status is false in both arms, a test whose status is true in the `full` arm). The answer is the child's **OS exit status**, read together with that run's collect record (H14): **Executed**: the collect record is complete, holds exactly that one sealed item with its sealed identity and nothing else, no claim contradicts the status, and the exit status is 0. **`failed` with `test not executed: <id>`**: the same collect record and exit status 97 (the plugin's status for a one-id run that ended with no passed call, H14 (3)): the test was collected and selected and did not pass or fail, as a skip, an xfail or a lost item. **`did not run` with `executed test evidence not available: <id>: <what>`** (cause `error`): any other evidence, which is inconsistent or missing evidence and never a result: no collect record or an incomplete one, a collection error, a node id listed twice, an item that is not that sealed id, the sealed item absent, a claim that contradicts the status (a missing or foreign start marker, an outcome line that is not `passed`, an `end` line that is not the status, a junit count other than one), a timeout, or an exit status other than 0, 1 and 97. An exit status of 1 is the test failing on the base: the Base_Proof is `failed` with `<arm> seed <n> was CAUGHT: <id>`, as for any CAUGHT run. A duplicate selection is inconsistent evidence. In the collect-only pass it refuses the Attempt (H14). In an arm run or a per-id run it gives `did not run`, never `failed: test not executed`. (Replaced by H14: the first version took the executed ids from the junit file; the second took a start marker that the plugin wrote before the body and signed the record with an HMAC. A body shares the memory of both. Neither rule applies now.) | Without the `@given` rule a property-style test could never close a hole, although the prompt asks for "example test or property". A junit file is written after the bodies ran, so a body can rewrite it. The answer of a sealed test is the exit status of its own one-id process, set by the bootstrapper from the judge's own word for that call (H14). The start marker and the outcome line are claims that can only remove an answer. |
| H6 | Requirement 11.3 baseline source | **The baseline is measured by the hardener and is never taken from the Drill_Record.** At the start of the Base_Proof of each Selected_Hole, before the Proposed_Diff is applied to any worktree in which a test runs (the apply-check worktree of H9 and the collect-only pass of H14 run no test body and come first; replaced by H14 where it changes), the hardener runs each arm (`examples`, `full`) at each seed (0, 1, 2) once on the stripped, unpatched Base_Commit tree, in the same proof isolation boundary (6 Gate_Runs, role `base`, `required` true, not cached across holes). The executed count of a run is the baseline for the same arm and seed. The six answers (arm, seed, verdict, exit code, executed count) are stored under `proofs.base.baseline_runs` (Req 16.4). The Base_Proof requires the arm floor of H5 for each of its six runs against the baseline of the same arm and seed. If a baseline run is not `ESCAPED`, or its executed count or isolation result is not available, the Base_Proof is `did not run` with the reason `baseline not green under the proof boundary: <verdict>` (or `baseline not available`), and no Proposed_Diff run starts. The `baseline_answers` of the Drill_Record are not read for this comparison, and the record holds no `source` key. | A proof tree is stripped of Forbidden_Material (Req 22.8) and can collect fewer tests than the unstripped tree that the drill ran, so only a baseline taken on the same stripped tree compares like with like (Req 11.3). The executed count of the stripped tree for the same arm and seed is the number that a new test must exceed. |
| H7 | Requirement 4.9 "every Fresh_Rabbit" | The Headcount_Record lists **every candidate whose patch was tried in a worktree**, planted or rejected, not only the accepted Fresh_Rabbits. `planted_count` counts those whose patch applied. Each one whose patch did not apply is in `plant_errors` and in `skipped_rabbit_ids`, and is named in the Harden_Record (H8). | The planter's proof planted rejected candidates too. `planted_count` counts them, and the headcount compares it with the listed ids. Listing only Fresh_Rabbits makes the count mismatch. |
| H8 | Unique fresh ids (Req 4.9, 13.12) | Every fresh candidate whose patch was tried gets the unique id `fresh-p<position>-<sanitized id>-r<k>` (for example `fresh-p1-AC-1-r1`), unique across the run and never equal to an id of the Drill_Record (if `k` would collide the bridge appends `-<n>` until it is free). `proofs.fresh.not_applied` in the Harden_Record names each candidate whose patch did not apply, with the git message. | The planter numbers `p<position>-<id>-r<k>` again, and the Drill_Record already holds `p1-AC-1-r1`. One merged record needs unique ids (Req 4.9), and Req 13.12 asks that the failures are named. |
| H9 | Requirement 10.4 apply check | Done in a **dedicated live worktree** (role `apply-check`) that applies the Proposed_Diff through `drill.live_worktree(..., patch=diff)`. The worktree is stripped and leak-scanned like every Proof_Worktree (Req 22.8), is on the live list and in the ledger (so the headcount sees it), runs **no test**, and has `required` false and `proof_isolation.result` `not required`. The bytes of every applied file are then compared with the Attempt bytes. A refusal of the diff or a differing byte is NOT CLOSED with the failing proof `attempt check` and the git message or the first differing path. | `live_worktree` applies with `git apply`, so a refusal is the same refusal. The byte compare adds a line-ending check at the same cost. The strip applies here because Req 22.8 lists the apply-check worktree. |
| H10 | Exit code when the run was stopped | `stopped` set (escaped process, removal failure, repository files changed) gives exit 1. Requirement 4.13 (exit 0) holds for a run that completed. | A stopped run did not finish its holes. |
| H11 | Proof isolation mechanism (Req 22.2) | An **exported tree** (no `.git`, forbidden material stripped, read-only by the sandbox) plus an **operating-system sandbox**: Landlock through `ctypes` on Linux, an AppContainer through `ctypes` and `icacls` on Windows 11. The sandbox is applied by a small launcher script that the gate starts in place of `python -m pytest`, so `procguard.run_contained` (Job Object, process snapshot) runs unchanged around it. See "Proof isolation". | The standard library and `pytest` are the only dependencies, no administrator or root right is needed, and a launcher keeps `procguard.py` and `gateenv.py` unchanged. An audit hook or an AST denylist is not isolation (Req 22.7). |
| H12 | Unselected holes (Req 2.11, 15.5, 15.6) | `holes.partition(selection, promise_ids)` returns `(selected, unselected)`. The state function takes only selected holes. `pipeline.assemble_promises` builds one entry per Hole: a processed entry for a selected hole, and `unselected_entry(hole)` (state `NOT RUN`, reason `not selected`, no failing proof, session `not started`, four proofs `did not run` with reason `not selected`, no diff, empty `isolation.worktrees`) for an unselected one. | A single list in position order keeps the table, the record and the apply lines derived from one source. |
| H13 | Source of the collection facts, the executed evidence and `tests_executed` | `gate.py` adds its new `detail` keys **only when an isolation is passed**. With no isolation `detail` is byte-identical to today, so the drill record writer and `records.py` see no new key. With an isolation (H14), the keys are as follows. `detail["judge"]` holds the records that the judge plugin wrote in the collect phase and in the run phase: per collected item its node id, defining file, line and `@given` status, the collection errors, the start markers, and each record's closing line. `detail["selected_test_ids"]` holds the node ids of the collect phase's judge record, in collection order. The `--collect-only -q` lines of standard output are only a cross-check of those ids, and a difference makes the run `DID_NOT_RUN`. (Replaced by H14: the first version read the selected ids from those standard-output lines.) `detail["executed_test_ids"]` holds the ids of the junit file, as before. They are a claim that is cross-checked against the run phase's start markers and never decide Req 11.7. `tests_executed` stays the junit count, cross-checked against the last pytest summary line (as before) and against the number of start markers. A mismatch is `compromised` with the reason `result cross-check failed`. `run` also takes `node_ids` (only together with an isolation): the per-id Gate_Runs of H14 pass exactly one sealed id. | The drill record codec lists the detail keys it keeps. Extra keys only inside the hardener's in-memory answers cannot reach it. The collect phase runs no test body, so its judge record is evidence. Everything written after a body started is a claim. |
| H14 | Which tests an Attempt added, and the evidence that they ran or caught (Req 8.9, 8.10, 11.3, 11.7, 12.2, 13.6, 22.7) | **The gate is the supervisor. It never imports Attempt code, and it never takes a process's account of itself as a grant. A grant is the operating system's exit status of a process that ran one sealed id alone.** **(1) Identity: collection is the authority (unchanged).** An added test exists only where the static listing of `attempt.py` and pytest's own pre-body collection agree exactly on four facts: node id, defining file, line and `@given` status. Any difference, any collection error or any missing fact refuses the Attempt (failing proof `attempt check`, no proof runs, no diff file; Req 8.10, 10.7). An unset `BaseFacts.base_py` refuses the Attempt. The agreed set is the **seal**, re-checked in the collect phase of every Gate_Run that holds the Proposed_Diff. The **import-time allowlist** stays: what runs when a New_Test_File is imported (module-level statements, decorators, defaults, annotations, class bodies) must be a construct that the allowlist names, so that no Attempt code runs before the collection is recorded. Function bodies, fixtures, `conftest`-free setup (`setup_method`, `setUp`), `request`, `sys`, `inspect`, `pickle` and the rest of ordinary test code are free: fixtures and parametrization are built by pytest natively inside the child process of (2). **(2) Evidence: one id, one child process, one exit status.** Each sealed id runs as its own one-id Gate_Run: `SeededPytestGate(isolation=iso).run(tree, arm, seed, timeout, node_ids=(id,))`, a child pytest process behind the existing Boundary protocol (the gate only starts it, waits for it and reads its status). The answer for the id is a pair: the **collect record** of that run (the plugin's body-free record of pytest's collection, which must hold exactly that one sealed item with its sealed identity) and the child's **OS exit status**. Status 0 is `executed`, 1 is `caught`, 97 is `not executed`, any other status is `no evidence`. The run-process lines of the plugin (`started`, `outcome`, `end`), the junit file and the summary line are **claims**. A claim that contradicts the status removes the answer (it becomes `no evidence`). A claim never turns a status into a better answer, and the absence of a claim never grants anything. **(3) Exit status 97.** pytest exits 0 for a skipped test, an xfailed test and a run whose item was deselected beside another passing item. In a one-id run (`--rr-judge-one`) the judge plugin therefore turns a status of 0 into 97 in `pytest_sessionfinish` unless exactly one item was selected, exactly one call report exists, it is `passed` (an xpass, which pytest also reports as `passed`, has `wasxfail` and does not count) and no other report of any phase failed. A run whose only item was deselected exits 5 and stays `no evidence`. The plugin counts the call reports itself and cross-checks pytest's own terminal-reporter statistics, so a body that sets `session.testsfailed = 0` makes pytest exit 0 and still reads 97. **(4) Escape and fresh: a catch is per id and alone.** A sealed id counts as a catch of a rabbit only when that id, run alone in its own process on the rabbit tree, exits 1, and the same id, run alone on the base tree (the Proposed_Diff without the rabbit), exits 0 both before the catch runs and after them. Shared-process runs (the arm runs of 12.1 and 13.5, which run every test in one process) can only **veto**: a shared run that is not `CAUGHT`, that is `CAUGHT` only by existing tests, or whose collection or claims are inconsistent removes the catch. A shared run never grants one. **(5) No keys.** There is no HMAC, no key, no key file, no `--rr-judge-key`, no `judge_keys` in `detail` and no judge-reach rule. A test body can read the plugin's memory; the design no longer pretends that it cannot. What the design gives instead: the grant is the exit status that the supervisor reads from the operating system, claims can only remove, and a body that makes its own process exit 0 is the same as a trivially passing test, which the Escape and Fresh proofs already reject. The in-process forges that the review of 28 Nov found (`logging.config` `resolve`, `functools.reduce(getattr, ...)`, `string.Formatter.get_field`, `unittest.mock.patch`, `session.testsfailed = 0`, a forged junit file, `os._exit(0)`) can no longer grant `executed` or `caught`; tests pin each. **(6) Opaque runs.** Every Gate_Run folder label is an opaque random token (`proofarea.opaque_label()`), so neither the working directory nor the label tells a test that it runs as the base, the escape or a per-id run. The per-id run on the base tree is repeated after the catch runs. **(7) What task 1.9 must give.** The supervisor reads the sandboxed process's own exit status, and that process cannot open, trace, read the memory of or signal the supervisor. Without an enforced boundary every proof stays `did not run` (Req 22.5); there is no interim boundary, no AST rule and no text scan that stands in for it (Req 22.7). **Where collection happens.** After the apply check and before any proof, a collect-only pass runs in the proof isolation (role `base`, `required` true) through the judge plugin, which records each collected item (node id, file, line, `@given` marker) before any test body runs. Added files are test modules only: no `conftest.py`, no `pytest.ini`, `pyproject.toml`, `setup.cfg` or `tox.ini` with a pytest section, no `__init__.py`, and no plugin declaration (`pytest_plugins`). JUnit is written after the bodies run, so it is a claim. **Requirement 11.7, strongest form.** In every round, each sealed id runs in its own process in each arm that selects it, and the process's exit status is the answer (2). No weaker form is used. A later round that needs a weaker form records it as a new decision row, naming the form and the reason, before any code changes. | Three review rounds showed that the static listing cannot be made complete by refusing dynamic binding forms by name, so pytest's own collection decides identity; the allowlist makes that collection happen before any Attempt code can change it. A fourth review (28 Nov) then showed that any judge that lives in the process of the test body can be forged, however many AST rules guard it: one line of test code (`logging.config.BaseConfigurator({}).resolve(...)`, `functools.reduce(getattr, ...)`, `string.Formatter().get_field(...)`, `unittest.mock.patch(...)`) reached the plugin in memory, took the HMAC key, set `session.testsfailed = 0` and made `assert False` read as `executed`. The reach rule that was meant to stop this was a denylist, so the next spelling got past it, and it also refused ordinary tests (`@pytest.fixture`, a `request` parameter, `setup_method`, `pickle`, `vars`, `sys.argv`, `eval('1+1')`, `inspect.signature`, `gc.collect`, `timeit`, `Decimal` parameters). The decision follows from where the authority sits: only a process outside the body's reach can say what happened inside it. The supervisor's own `wait` on the child gives that, and pytest's exit status is a coarse but honest summary (0 passed, 1 failed). The plugin only has to make sure that a 0 means one passed call. What a body can still do from inside is exit 0, which is the trivially passing test that the Escape and Fresh proofs reject because it cannot fail on a rabbit. |
| H15 | Reading of Req 15.1, 15.3, 16.7 and 16.11 on "every worktree" (numbered H14 until 27 Nov 2026; renumbered when H14 was given to the collection decision, content unchanged) | Each worktree object of the `isolation` record carries a **top-level boolean `required`** (a sibling of `role`, `path` and `proof_isolation`, not a key inside `proof_isolation`). `required` is `true` for a worktree in which a test runs (every `base`, `escape`, `fresh` and `collateral` worktree, the baseline worktrees of H6 included) and `false` for the `agent` and `apply-check` worktrees, which run no test. A promise is CLOSED, and a record is valid as CLOSED, only if the four proofs are `passed` and **every worktree with `required` true has `proof_isolation.result` `enforced`**. The state function takes the list of `(role, required, result)` triples of the promise and applies that rule. A worktree with `required` false must hold the result `not required`. The loader adds, as a soundness rule, that a CLOSED promise holds at least one required worktree for each of `base`, `escape`, `fresh` and `collateral`, each with `self_test` `passed`, a clean `leak_scan` and `canary_result` `unchanged`. | Taken literally, "any worktree has a result other than `enforced`" would reject every CLOSED record, because the agent and the apply-check worktrees run no test. A top-level `required` lets the loader and the state function read the flag without opening `proof_isolation`. |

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
| **Source read, pytest 9.2.0 and Hypothesis 6.150.0 of the project's `.venv`, 27 Nov 2026:** `_pytest/unittest.py` (`pytest_pycollect_makeitem`) collects every `unittest.TestCase` subclass that the module namespace holds, whatever its name. `_pytest/python.py` calls a `pytest_generate_tests` of the test module, and one of the test class through `cls()`, during collection, and passes every imported test module to `pluginmanager.consider_module`, which loads its `pytest_plugins`. `_pytest/_code/code.py` (`getfslineno`, the source of an item's reported location) unwraps `__wrapped__` and follows a `place_as` attribute. `_hypothesis_pytestplugin.py` adds the `hypothesis` marker in `pytest_collection_modifyitems` to each item for which `is_hypothesis_test(item.obj)` holds. | installed source | H14: an imported class under any name, a `pytest_*` function, a `pytest_plugins` binding, and an attribute stored on a function all change what pytest collects or where it says an item is defined. The allowlist refuses each one. The judge plugin takes the file and line from the code object itself, and the `@given` status after `pytest_collection_modifyitems`. |

### Size of a run

For H selected holes, E escaped rabbits per hole, F fresh rabbits per hole (`--fresh`), C re-run catches: sessions `2H` (one hardener, one planter breeding). Worktrees per hole: 1 session, 1 apply check, 1 collect-only pass (H14), 6 base, 6 stripped-baseline, 2 per escaped rabbit, 2 per fresh rabbit, one per collateral re-run, plus the planter's own. Sample B at one hole: about 1 + 1 + 1 + 6 + 6 + 2 + 2 + 8 = 27 worktrees and 24 Gate_Runs, plus the planter's. The per-id Gate_Runs of H14 add, for S sealed tests of which P have the agreed `@given` status false, `3 x (P + S)` Gate_Runs (each a collect process and a run process). They reuse the tree export of the base run of the same arm and seed, add no export of their own, and each gets a fresh Proof_Scratch. Three sealed tests, two of them plain, add 15 Gate_Runs. The seal holds at most 40 tests (H14), so the worst case is 240. A tree export (a file copy) happens once per Gate_Run that is not a per-id run, and once for the collect-only pass. A per-id Gate_Run never exports. The boundary start with its self-test happens once per proof (a per-id boundary start does not re-run the self-test). Credits: two sessions per hole and two usage readings. Everything runs one at a time because of the Turn.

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
    S3 --> S4{"Attempt_Check (paths, shape, constructs, imports, import-time allowlist, static listing)"}
    S4 -->|"refused or empty"| NC2["NOT CLOSED: attempt check, no proof, no diff file"]
    S4 --> S5["Proposed_Diff computed by git; worktree removed"]
    S5 --> S6["apply check: dedicated live worktree, strip + leak scan, apply diff, byte compare, no test"]
    S6 -->|"fails"| NC2
    S6 --> S7["collect-only pass (H14): role base, in the Proof_Isolation, judge plugin, no test body"]
    S7 -->|"boundary not enforced"| NC3
    S7 --> S8{"identity check: listing and collection agree on node id, file, line, @given"}
    S8 -->|"difference, collection error or missing fact"| NC2
    S8 --> P1["Proof 1 base: stripped baseline, 3 rounds x 2 arms with the seal re-checked, per-id runs; each Gate_Run in the Proof_Isolation"]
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
  attempt.py         # Attempt, parse_status_z, check_attempt, new_test_file_path_ok, check_diff_paths, listed_tests (pure); arm_floor and added_test_ids are derived from the seal (H14)
  imports.py         # allowed_imports, scan_imports, find_forbidden_constructs (pure, ast)
  importtime.py      # the import-time allowlist of H14: find_import_time_fault, the allowed constructs and callees as constants (pure, ast)
  collection.py      # JudgeItem, JudgeRecord, parse_judge_record, ListedTest, Seal, compare_collection, recheck_seal, per_id_answer (exit status 0/1/97 plus a collect record; claims only veto), run_fault, arm_floor (pure; no key, no MAC)
  judge_plugin.py    # stand-alone pytest plugin (stdlib and pytest only, imports nothing of redrabbit): records the collection (body-free), the claims of a run and, in a one-id run, turns a 0 without exactly one passed call into 97; copied into the run area and loaded with -p
  judge_boot.py      # the bootstrapper of every boundary run (stdlib and pytest only, imports nothing of redrabbit): runs under -I, pins pytest and the plugins, calls pytest.main, ends with os._exit (H14)
  states.py          # ProofResult, HoleFacts, hole_state, next_step (pure)
  proofs.py          # judge_base, judge_escape, judge_fresh, judge_collateral, accept_fresh, with_isolation (pure); is_per_id_catch, shared_run_veto (pure, H14; replaced is_sealed_catch and belongs_to_new_file)
  prompt.py          # build_prompt, shared_substring_len, BANNED_WORDS (pure)
  forbidden.py       # forbidden_paths (pure), delete_forbidden, hide_deleted, leak_scan (file system + git update-index)
  session.py         # run_session: worktree, strip, guarded_run, Attempt reading, diff
  gateruns.py        # run_collect (the collect-only pass of H14); run_arm: live worktree, strip, export, boundary, SeededPytestGate(isolation=...), the per-id runs; GateRunRecord, PerIdRun, CatchRuns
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
  test_harden_importtime.py  test_harden_collection.py  test_harden_judge_plugin.py  test_harden_bypasses.py
  test_harden_per_id.py  test_harden_forges.py  test_harden_review_fixes.py  test_harden_review2_fixes.py
  test_harden_review2b_fixes.py  test_harden_review2c_fixes.py
  test_harden_isolation_paths.py  test_harden_isolation_linux.py  test_harden_isolation_windows.py
  test_harden_boundary.py  test_harden_boundary_judge.py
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
def hide_deleted(worktree: Path, paths: Sequence[str]) -> None     # skip-worktree via one guarded sparse read-tree -mu HEAD (_guard lists no update-index)
def leak_scan(worktree: Path, material: Material) -> ScanResult     # ScanResult(clean, first, scanned, skipped_large)
```

The same function `prepare_worktree(handle, role, material) -> PrepFacts` runs in **every** worktree that the Hardener creates for a promise: the Hardener_Worktree (`agent`), the apply-check worktree and every Proof_Worktree (`base`, `escape`, `fresh`, `collateral`), including the stripped-baseline worktrees (Req 6.3, 6.5, 22.8). `PrepFacts` holds `deleted_count`, `deleted_paths` (first 200), `leak_scan` (`clean` or the first matching path) and `fault` (empty or the setup fault). A proof worktree whose scan finds a match, or whose strip fails, gives `did not run` for that proof with the reason `forbidden material on disk: <first path>` (Req 22.8), cause `error`, and no Gate_Run starts in it. The strip applies to the worktree **before** the tree export, and the export copies only what is on the disk, so a stripped path is never in the proof tree.

Preparation, in order, inside `drill.live_worktree(repo, base, entry_id, patch, ledger)` (the patch is `None` for the agent worktree and the Proposed_Diff or the joined patch for the others; the strip runs after the patch is applied, so a rabbit patch or a New_Test_File that creates a forbidden name is also removed from the disk and reported):

1. `git ls-files -z` of the worktree gives the tracked set. `forbidden_paths` returns every tracked path that matches, compared with `casefold` and `\` read as `/`: lies under `.kiro/red-rabbit/` or `.kiro/hooks/`; file name in `FORBIDDEN_FILE_NAMES` or ends in `.diff`; any directory component in `FORBIDDEN_DIR_NAMES`; equals or lies under an `extra_paths` entry.
2. Delete those files from the disk (clear a read-only bit first; folders emptied this way are removed with `worktree._remove_tree`). Nothing is copied or linked in (Req 6.11).
3. `hide_deleted` sets skip-worktree with one guarded `git read-tree -mu HEAD` under a temporary sparse-checkout pattern file that excludes exactly the deleted paths (`_guard.py` lists no `update-index`; allowing it would be a one-line change). It runs for the `agent` role only, because only `guarded_run` checks `git status`; in the other roles the deleted paths are simply gone from the disk and the export. The strip walk and the leak scan fail closed: a folder that cannot be listed, an entry that cannot be stat-ed, a file that cannot be read, a listed file that `lstat` cannot find, or a Windows path of 260 or more characters (256 for a listing; counted both in characters and in UTF-16 code units, so an emoji path is measured as Windows measures it) raises `UnseenPathError`, and `prepare_worktree` returns the fault `cannot check the worktree: <reason>` in every role; a witness is never reported deleted nor the disk clean over an unseen path.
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
    base_py: Mapping[str, bytes] | None = None   # dependency source: bytes of every Base_Commit .py file (H14);
                                                 #   None means "not produced" and refuses the Attempt

@dataclass(frozen=True)
class ListedTest:                       # one test that the static listing says the collection must hold (H14)
    node_id: str                        # path::name or path::Class::name, no parameter part
    file: str                           # the New_Test_File that defines it (POSIX, repo-relative)
    line: int                           # 1-based first line of the definition as the code object records it:
                                        #   the first decorator's line, else the def line
    given: bool                         # a decorator resolves to hypothesis.given

@dataclass(frozen=True)
class AttemptVerdict:
    accepted: bool
    empty: bool                         # True only for "no test written"
    reason: str                         # "" when accepted
    first_path: str | None
    new_files: tuple[str, ...]          # accepted paths, status order
    listed: tuple[ListedTest, ...]      # the static listing (H14); replaced by H14: the first version held
                                        #   arm_floor and added_test_ids here; both now come from the seal

def parse_status_z(data: bytes) -> list[StatusEntry]               # pure; never raises
def new_test_file_path_ok(path: str, base: BaseFacts, is_test_path: Callable[[str], bool]) -> bool
def check_attempt(attempt: Attempt, base: BaseFacts,
                  is_test_path: Callable[[str], bool] | None = None) -> AttemptVerdict   # pure, total
def check_diff_paths(diff_text: str, base: BaseFacts, is_test_path=None) -> str | None      # None when fine
def listed_tests(files: Mapping[str, bytes]) -> tuple[ListedTest, ...] | str    # the listing, or a refusal reason
def allowed_imports(base_py: Mapping[str, bytes], requirement_texts: Sequence[str]) -> frozenset[str]
def find_forbidden_constructs(source: str) -> tuple[int, str] | None     # (line, construct)
def find_bad_imports(source: str, allowed: frozenset[str]) -> tuple[int, str] | None
def find_import_time_fault(source: str) -> tuple[int, str] | None        # importtime.py (H14): (line, construct)
```

`is_test_path` is injectable so the pure modules import and test without the planter (Req 18.5). When it is `None`, `check_attempt` imports `redrabbit.planter.rules.is_test_path` at call time. Pure tests inject `_harden_world.stand_in_is_test_path`, a pinned copy of the rule in the test folder, and a pin test compares it with the planter's when the planter is importable.

`new_test_file_path_ok(path)` is true only when **all** hold: the path is POSIX with no `\`, no `..`, no `.` and no empty component and no control character; it starts with `<tests_path>/`; `is_test_path(path)`; the file name matches `^test_[A-Za-z0-9_]+\.py$`; no path component is in `FORBIDDEN_DIR_NAMES` and the file name is not in `FORBIDDEN_FILE_NAMES` (so the strip of Req 6.3 can never silently delete a New_Test_File); `path.casefold()` is not in `base_paths` and no Base_Commit path lies under it. Symbolic links and non-regular files are refused by `check_attempt` from `AttemptFile`.

`check_attempt` order, first fault wins, walking `entries` in status order:

1. No entry: `empty = True`, reason `no test written`. When there is an entry and `base.base_py` is `None` (the dependency source was not produced): reason `dependency source not available` (H14). A missing source is never read as "the Base_Commit imports nothing".
2. Per entry: code must be `??`; `orig_path` must be `None`; the path must pass `new_test_file_path_ok`; the file must be regular, not a link, readable; the name must not be `conftest.py` or `__init__.py`; the extension `.py`. A synthetic `H` entry is refused with `recreated a deleted path`.
3. Per file: UTF-8, at most 65,536 bytes, `ast.parse` succeeds, at least one top-level `def test_*` or `class Test*`. More than 5 files refuses the whole Attempt (reason names the count).
4. Per file: `find_forbidden_constructs`. It builds an alias map from the file's imports (`import time as t`, `from pytest import mark, skip`, `from time import sleep`) and rejects any reference (call, decorator or bare attribute, so `marks=pytest.mark.skip` is caught) that resolves to `pytest.mark.skip`, `pytest.mark.skipif`, `pytest.mark.xfail`, `pytest.skip`, `pytest.xfail`, `pytest.importorskip`, `unittest.skip` or `time.sleep`.
5. Per file: `find_bad_imports`. Top-level name of every `import` and `from ... import` that is not in `allowed_imports`; relative imports (`level > 0`) count as the project's own package; `__import__(x)`, `importlib.import_module(x)` and `import_module(x)` (when imported from `importlib`) need a string literal `x` in the allowed set, and a non-literal is refused with file and line.
6. Per file: `importtime.find_import_time_fault` (H14). Every construct that runs when the file is imported must be one that the import-time allowlist of "Collection as the authority (H14)" names. The first other construct refuses the Attempt with the file, the line and the construct. Function bodies are not part of this step (steps 4 and 5 still scan them). (Replaced by H14: the first version refused a list of dynamic binding forms by name in `_listing_fault`. That denylist is removed, because the review rounds found forms it did not name.)
7. `listed_tests` over the accepted files: the static listing (below). An empty listing refuses the Attempt with `no test listed`.

`allowed_imports` is the union of `sys.stdlib_module_names`, `pytest`, the project's own top-level names (first component of every Base_Commit `.py` path, the stem of root files, and for paths under `src/` the second component), every top-level name imported by a Base_Commit `.py` file (files over 1 MB or that fail `ast.parse` are skipped and counted in the record), and `hypothesis` only when a `requirements*.txt` or `pyproject.toml` of the Base_Commit names it (case-insensitive word match) or a Base_Commit file imports it.

`listed_tests(files)` (H14) is the static listing: what the collection must hold. For each accepted file it lists every test that pytest's default rules (`python_classes = Test`, `python_functions = test`) collect from a definition in that file. These are each top-level `def test*` and `async def test*` that is not a `pytest.fixture`; each `test*` method of a top-level or nested `class Test*` that has no base and no `__init__` or `__new__`; and each `test*` method of a class defined in the file whose single base resolves to `unittest.TestCase` or `unittest.IsolatedAsyncioTestCase` (`runTest` when the class has no `test*` method). Each entry is a `ListedTest`: the node id without a parameter part, the file, the line (the first decorator's line, else the `def` line, which is the code object's `co_firstlineno`), and whether a decorator resolves to `hypothesis.given` through the file's own imports. The allowlist of step 6 is what lets a direct reading of the definitions be complete: no allowed construct binds a name at run time, stores an attribute or changes a class after its statement ran. The listing never decides alone. It is one side of the identity check, and pytest's own collection is the other (H14). A base configuration that changes pytest's naming rules makes the two sides differ, which refuses the Attempt and never accepts one.

`arm_floor` and `added_test_ids` (Req 11.3, 11.7, H5) are derived from the seal, after the identity check, by `collection.arm_floor(seal)` and the seal's node ids. See "Collection as the authority (H14)". (Replaced by H14: in the first version `arm_floor(files)` and `added_test_ids(files)` read the AST of the accepted files and were the authority. A test that a dynamic binding added was missing from both, so a plain test injected beside a lone `@given` test left the `examples` floor at `equal` and was never checked for Req 11.7.)

`check_diff_paths(diff_text, ...)` parses `diff --git a/<p> b/<p>` headers (same two tokens, no quoting), requires a `new file mode 100644` line for each, and applies `new_test_file_path_ok` to `<p>`. A diff with any other header kind (rename, copy, delete, mode change, binary) is refused. It is the check behind Req 10.2, 10.5 and 10.6.

### The proposed diff (`session.py`, `output.py`)

Inside the session worktree, after `check_attempt` accepted: `git add --intent-to-add -- <new_files>` (argument list), then `git -c core.autocrlf=false diff --no-color --no-ext-diff --no-textconv <base_commit> -- <new_files>` with standard output redirected into a file opened `"wb"` and read back with `open(..., "rb")`, so carriage returns survive (the planter does the same for the same reason). Standard error is captured with `encoding="utf-8", errors="replace"`. A non-zero exit, an empty diff, or a `check_diff_paths` refusal gives NOT CLOSED `attempt check`. The agent never writes a diff.

Apply check (H9, Req 10.4): a dedicated live worktree, role `apply-check`: `drill.live_worktree(repo, base, id, patch=diff_text, ledger)`, then `prepare_worktree` (strip and leak scan, Req 22.8). The worktree is on the live list, in the ledger and in the headcount like every other, and **no test runs in it** (`required` false, `proof_isolation.result` `not required`). `PatchApplyError` gives NOT CLOSED `attempt check` with the git message. Then each new file's bytes on disk are compared with the Attempt bytes; a difference gives `diff does not reproduce <path>`. A leak-scan match gives `attempt check` too, with the reason `forbidden material on disk: <first path>`.

Written to `<Out_Folder>/p<position>-<sanitized id>/proposed-tests.diff` through `output.atomic_write_bytes`, only when the failing proof is not `attempt check` or `hardener session` (Req 10.7). The sanitizing function is the planter's `claims.sanitize_promise_id`, imported at call time; a pure fallback is not provided (Req 18.1 forbids duplicating it), so a run without the planter has already been refused by the capability check.

### Collection as the authority (H14) (`importtime.py`, `collection.py`, `judge_plugin.py`, `gateruns.py`)

*Why.* The static listing reads text, and pytest decides what runs. Three review rounds found binding forms that the listing did not see (H14). So pytest's own collection decides which tests the Attempt added. A plugin that the judge owns records that collection, and the listing must agree with it exactly. Evidence of a run is another matter: a fourth review showed that anything a test body shares memory with can be forged, so the grant is the exit status of a one-id child process that the gate supervises (H14 (2)), and the plugin's lines about a run are claims.

Order for one Selected_Hole: (1) the Attempt_Check with the import-time allowlist and the listing (static, pure); (2) the Proposed_Diff and the apply check (H9); (3) the collect-only pass; (4) the identity check, which gives the seal or refuses the Attempt; (5) the Base_Proof (the stripped baseline of H6, the six arm runs with the seal re-checked, the per-id runs); (6) escape, fresh, collateral. Step 1 ends before anything imports a New_Test_File, so the only Attempt code that runs at import time in steps 3 to 6 is code of an allowed construct. The modules it imports are base, standard-library or installed code.

#### The import-time allowlist (`importtime.py`)

`find_import_time_fault(source)` walks every construct that runs when the module is imported and returns `(line, construct)` for the first one that this table does not allow. Names resolve through the file's own `import` statements only, never through a project module. A **value** is one of: literal data (what `ast.literal_eval` accepts); a builtin type name (`int`, `float`, `complex`, `str`, `bytes`, `bytearray`, `bool`, `list`, `tuple`, `dict`, `set`, `frozenset`, `object`, `type`); a name bound earlier in the same file by an import or by an allowed assignment; an attribute chain on such a name when the name is an imported module or an allowed library object (`math.pi`, `hypothesis.HealthCheck.too_slow`); a call of an allowed callee whose arguments are values; a list, tuple, set or dict display of values.

| Construct that runs at import time | Allowed | Refused (examples, not a complete list) |
|---|---|---|
| Module-level statements | a docstring (a string constant expression statement); `from __future__ import annotations`; `import m`, `import m as n`; `from m import a` and `from m import a as b` (relative imports too); `NAME = <value>`; `NAME: <annotation> = <value>`; `NAME: <annotation>`; `def` and `async def` (rows below); `class` (rows below) | any other expression statement, a call statement, `if`, `for`, `while`, `try`, `with`, `match`, `assert`, `del`, `global`, `nonlocal`, an augmented assignment, `:=`, an attribute, subscript or unpacking target, `from m import *` |
| Names bound at module level or in a class body | a plain name, bound once in its scope | a dunder name (`__getattr__`, `__dir__`, `__test__`, `__path__`, any `__*__`), a name that starts with `pytest_` (`pytest_plugins`, `pytest_generate_tests`, any hook name), a second binding of a name, and an import or assignment that binds a name starting with `test` or `Test` (except `TestCase` and `IsolatedAsyncioTestCase` imported from `unittest`, which hold no test of their own) |
| Decorators of a `def` | through the file's imports: `pytest.fixture` (bare, or called with literal keyword arguments; `ids` and `params` literal only); `pytest.mark.<name>`, bare or called with values, for every mark name except `skip`, `skipif`, `xfail` (Req 8.6) and `hypothesis` (`parametrize` takes literal `argnames`, `ids` and `indirect`, and `argvalues` made of values and `pytest.param(<values>, id=<literal>, marks=<allowed marks>)`); `hypothesis.given` with strategy values; `hypothesis.settings` with keyword values; `hypothesis.example` with literal arguments; `hypothesis.strategies.composite` (bare); `staticmethod` and `classmethod` in a class body | a decorator defined in the file or imported from the project (applying it runs the hardener's code at import time), `functools.wraps`, any other callee, a callable `ids` |
| Decorators of a `class` | `pytest.mark.<name>` as for a `def` | every other decorator |
| Calls outside decorators | `hypothesis.strategies.<name>` for the names of the constant `ALLOWED_STRATEGIES` (`integers`, `floats`, `booleans`, `text`, `characters`, `binary`, `none`, `just`, `sampled_from`, `one_of`, `lists`, `tuples`, `sets`, `frozensets`, `dictionaries`, `fixed_dictionaries`, `from_regex`, `decimals`, `fractions`, `dates`, `times`, `datetimes`, `timedeltas`, `uuids`, `from_type`, `builds`); the strategy methods `.map`, `.filter` and `.flatmap`; `pytest.param`; `pytest.mark.<name>(...)` as a value of `marks=`. Arguments are values. The only callable arguments are a lambda, a name bound by a `def` of the file, or a builtin type name, and only as the single argument of `.map`, `.filter` or `.flatmap` or as the first argument of `builds`; a call of a name of the constant `DATA_CONSTRUCTORS` (`decimal.Decimal`, `fractions.Fraction`, `datetime.date`, `datetime.datetime`, `datetime.time`, `datetime.timedelta`, `datetime.timezone`, `uuid.UUID`, `pathlib.PurePath`, `pathlib.PurePosixPath`, `pathlib.PureWindowsPath`, `collections.Counter`, `collections.OrderedDict`, `collections.deque`) with literal arguments, as a value (`parametrize('v', [Decimal('1')])`) | every other call: `sys._getframe`, `inspect.currentframe`, `dict.update`, `operator.methodcaller`, `pickle.loads`, `exec`, `eval`, `globals`, `setattr`, `getattr`, `vars`, `print`, `open`, a call of a class or function of the file, a call of a project name |
| Default values of parameters (positional and keyword-only) of a `def` or a lambda | literal data only. A lambda body is free | every other expression in a default (a default runs when the `def` or the lambda is evaluated, so `st.integers().map(lambda x, _=<expr>: x)` would evaluate `<expr>` at import) |
| Annotations (parameters, return, `NAME: <annotation>` at module and class level) | a string constant; `None`; a name or an attribute chain (no call, no attribute that starts with `_`); a subscript whose value is a builtin type name or a name imported from `typing` or `collections.abc`, with allowed annotations inside; `X | Y` of allowed annotations where, unless the file has `from __future__ import annotations`, each side is `None`, a builtin type name, a `typing` or `collections.abc` name, or a subscript or union of those (`|` calls the operands' `__or__` at `def` time); a private attribute (`app._boom`), a `|` with a class of a project or library module (`app.Obj | None`) when annotations are evaluated | | a call, a lambda, a subscript of a class of the file (it would run that class's `__class_getitem__`), any other expression |
| Class statements | no keyword (no `metaclass=`, no class argument); bases empty, `object`, `unittest.TestCase` or `unittest.IsolatedAsyncioTestCase` through the file's imports | a base defined in the file or imported from anywhere else (its `__init_subclass__` would run at import time, and pytest would collect inherited tests), any other base expression |
| Class bodies | a docstring; `NAME = <value>`, `NAME: <annotation> = <value>`, `NAME: <annotation>`; `def` and `async def` with the rows above; a nested `class` with these rows. In a class body no `def` may have a dunder name. pytest builds an instance of every test class during collection (`Class.collect` -> `newinstance()` -> `parsefactories` -> `dir()`; for unittest classes `self.obj("runTest")`), so any dunder method runs before the judge records | every statement that the module row refuses, an assignment to a dunder name (so `__test__ = False` is refused), and a `def` with a dunder name (`__dir__`, `__init__` of a `TestCase` subclass, `__del__`, `__getattr__`, `__getattribute__`, `__new__` and the rest), because a dunder method could forge the record |
| Function bodies | free: nothing in a body runs during import or collection | (steps 4 and 5 of `check_attempt` still scan bodies for the constructs of Req 8.6 and the imports of Req 9) |

The forms that the review rounds found are refused by this table, each by name of the row: frame writes (`sys._getframe(...)`, `inspect.currentframe()`), `dict.update(frame.f_globals, ...)`, `operator.methodcaller('update', ...)` and `pickle.loads(...)` are calls of callees that are not allowed; a keyword-only default with a side effect is a default that is not literal data; a generator that uses `_getframe(1)` can only run at import through a call or a loop, and neither is allowed; an imported `unittest` class under a new name is an import or assignment that pytest would collect, which the identity check refuses even when the name does not start with `Test`; a module `__getattr__` is a dunder name.

**Rules that the table implies and the tests pin (Req 8.12).** These are part of the contract of `find_import_time_fault`; each refusal carries the quoted construct text, which the Attempt record shows to the reader.
- *Totality.* An unparsable source gives `(1, "source that does not parse")`; a `RecursionError` or `MemoryError` while checking gives `(1, "nesting that is too deep to check")`; any other exception gives `(1, "check failed: <type name>")`. The line of every other result is the line of the refused node, and the first refusal in evaluation order wins. This explicit order is the one Requirement 8.12 refers to; it is the checker's order, not always the order in which Python evaluates the file. For one statement that order is: for an assignment, the target form, then the value, then the check and binding of the name; for an annotated assignment, the target form, then the annotation, then the value, then the name (Python evaluates the value first); for a `def`: type parameters, dunder name in a class body, decorators, defaults, annotations (parameters, then return), then the binding; for a `class`: keywords, type parameters, the number of bases, the base, decorators (Python evaluates them before the bases), the body, then the binding.
- *Statement forms.* An expression statement is allowed only as a string constant (the refusal reads `call statement` for a call and `expression statement` otherwise); `import` and `from ... import` are refused inside a class body (`import in a class body`); `from __future__ import` takes `annotations` only, and makes later annotations lazy; a star import, a chained assignment (`a = b = 1`), a non-name target (`attribute target`, `subscript target`, `unpacking target`) and a `def` or `class` with type parameters are refused; a statement kind that the table does not name is refused under its own name (`if statement`, `try statement`, `match statement`, `type statement`).
- *Names.* A name is looked up in its own scope and then in the module scope, never in an enclosing class. A name bound twice in one scope is `second binding of <name>`. An annotation without a value binds nothing but its name is still checked for the dunder and `pytest_` rules.
- *Values.* `...` is never data. Arithmetic is a value only when `ast.literal_eval` accepts it. A name of the file bound by `def` or `class` is not a value. A display (list, tuple, set, dict) is a value of its elements; a starred element and a `**` entry are refused. A lambda is a value only as the callable argument of `.map`, `.filter`, `.flatmap` and `builds`, and its defaults must be literal data. An attribute chain is a value only on an imported library name or a library object, and no link of it may start with an underscore. A call with a starred argument or a `**` keyword is refused.
- *Marks.* `pytestmark` takes only marks or a list or tuple of marks, bare or called. A mark call takes literal arguments only. `filterwarnings` takes string arguments whose category field is empty or an identifier (a dotted category would make pytest import a module). `parametrize` takes at most two positional arguments, the keywords `argnames`, `argvalues`, `ids`, `indirect` and `scope`, and `argvalues` as literal data, a name of the file bound to literal data, or a list or tuple of literal data, data-constructor calls and `pytest.param` calls. `pytest.param` takes values that are literal data or calls of a `DATA_CONSTRUCTORS` name with literal arguments, an `id` that is a string literal and `marks` that are allowed marks.
- *Decorators.* `pytest.fixture` is the only decorator of its function (a second decorator of any kind is refused); it takes keyword arguments `scope`, `params`, `autouse`, `ids` and `name`, literal. `hypothesis.given` and `hypothesis.example` must be called; `hypothesis.settings` takes keyword arguments only; `hypothesis.strategies.composite` is bare; `staticmethod` and `classmethod` are bare and only in a class body. A class takes mark decorators only.
- *Strategies.* `from_type` takes exactly one builtin type name. `builds` takes a callable first. `.map`, `.filter` and `.flatmap` take exactly one positional callable and only on a strategy. A call of a name in `STRING_CODE_CALLEES`, or of any attribute of a module in `_CODE_RUNNING_MODULES` (`timeit`, `code`, `codeop`, `runpy`, `doctest`, `pdb`, `bdb`, `cProfile`, `profile`, `trace`, `pickle`, `marshal`, `shelve`; `bdb` and `shelve` have no entry in `STRING_CODE_CALLEES`), is refused as `call of <name>, which runs code given as a string` whatever the attribute.
- *Annotations.* A string, `None`, a name, an attribute chain without a private link, a subscript of a builtin type name or of a name from `typing` or `collections.abc`, and a union of these (a union operand must also be `None`, a builtin type, a `typing` or `collections.abc` name, or a subscript or union of those, unless annotations are lazy). At the top level of an annotation a number or any other constant that is not a string or `None` is refused; inside the brackets of a subscript any constant is accepted (`Literal[1]` passes).

**The allowlist is not proven sound by itself.** It rests on a review of each allowed callee: in the installed pytest 9.2.0 and Hypothesis 6.150.0, a call at import time must not call any value that the hardener wrote (a function, lambda, class or object of the file) and must not read the caller's frame or globals. Example: `LazyStrategy.map` and `LazyStrategy.filter` store the callable and build the strategy at first use (`hypothesis/strategies/_internal/lazy.py`), so a lambda passed there is first called during a draw, inside a test body. The review result is a constant in `importtime.py` next to each name (the version and the file read), a pin test fails when the installed pytest or Hypothesis differs from the reviewed version, and a callee that calls back is removed from the list. The identity check is the second line: any collection that the listing did not predict refuses the Attempt. The allowlist is an Attempt_Check rule. It is not counted as proof isolation (Req 22.7), and the boundary of Requirement 22 still holds every process that imports a New_Test_File.

Added files are test modules only. The path rule of `new_test_file_path_ok` (`tests/**/test_*.py`) already excludes `pytest.ini`, `pyproject.toml`, `setup.cfg` and `tox.ini`, and `check_attempt` refuses `conftest.py` and `__init__.py` (Req 8.4). The allowlist refuses `pytest_plugins` and every `pytest_*` name, because pytest loads the `pytest_plugins` of a test module and calls a `pytest_generate_tests` of a test module or a test class during collection (research summary).

#### The library rule and the standard library (`imports.py`)

The import-time allowlist is kept. The *judge-reach rule* (`find_judge_reach`, `REACH_CONSTRUCTS`, `REACH_ATTRIBUTES`, `REACH_PARAMETERS`, `JUDGE_TEXTS`, the protected-root assignment rule and the call-reach checks) is **deleted** (H14 (5)): a denylist of spellings never covered the class, and it refused ordinary tests (finding 2 of the 28 Nov review). Test bodies, fixtures (`@pytest.fixture`), `request`, `setup_method`, `setUp` and the xunit names are free again, and so is any standard-library name that the library rule (Req 9) allows. The import-time allowlist still decides what may run at import. Req 8.6 and 9.3 stay as Attempt_Check rules and are not isolation (Req 22.7). **Standard-library names (finding 3).** A module is standard library when it is in `sys.stdlib_module_names`, in the constant `STDLIB_NAMES`, **or** when it is a top-level module or package of the interpreter's standard-library folder (`sysconfig.get_paths()["stdlib"]`, listed at run time, not `site-packages`). Debian and Ubuntu add modules there (`_distutils_system_mod`, `_sysconfigdata__linux_x86_64-linux-gnu`, `sitecustomize`) that no constant lists. The base-import rule still decides whether the Attempt may import such a name.

**Rewrite contract (Req 9.7 to 9.12).** `imports.py` works on source text with the `ast` module and touches the disk only once, when `STDLIB_NAMES` is built (and on each call of `stdlib_folder_names()`), to list the interpreter's library folders. Its parts are: a total parse (anything but `str` or a parse failure gives no tree); an alias map `Aliases` built from import statements and from every `=`, annotated and `:=` rebinding of a plain name, settled by a work queue that re-evaluates a rebinding only when a name its value mentions gained a target (the work counter is compared with the module constant `ALIAS_WORK_LIMIT` at call time, so a test can lower it); `resolve` turns a name chain or a literal import call into dotted names; the three scans (`find_forbidden_constructs`, `scan_imports` with `find_bad_imports`, `find_unsafe_imports`) over that map; `stdlib_folder_names()` reading `sysconfig.get_paths()` at call time; and `scan_base_imports`, `allowed_imports`. Only the targets of *rebindings* are filtered: one is kept when it can reach a name a check reads (`RESOLVED_NAMES`, their prefixes, anything inside a forbidden name); import statements always bind. A name is compared with the forbidden names by its first components only (as many as the longest forbidden name has), and the scans keep the call depth of the version before the rewrite, so the nesting limit is unchanged. Public names, signatures, return shapes and refusal strings are pinned by `test_harden_imports.py` and by `attempt.py`, `bodycheck.py` and `session.py`.


#### The judge plugin (`judge_plugin.py`)

A stand-alone module: the standard library and `pytest` only, nothing of `redrabbit` (as `isolate_launcher.py`). For each boundary run, `proofarea` copies it to `<run>/judge/rr_judge_plugin.py`, outside `tree` and `scratch`. `plan_boundary` adds that folder as a read root, and the sandbox gives no write right to it. `proofarea` also copies the bootstrapper `judge_boot.py` to `<run>/judge/rr_judge_boot.py`. `isolation.judge_command` turns `<python> [flags] -m pytest <args>` into `<python> [flags] -I <run>/judge/rr_judge_boot.py -p no:cacheprovider -p no:xdist -o addopts= -p rr_judge_plugin --rr-judge-out=<scratch>/judge-<n>.jsonl <args>`, so pytest is never started through `-m` and a `pytest/__main__.py`, `pytest.py`, `rr_judge_plugin.py` or `sitecustomize.py` of the tree is never the code that runs. Under `-I` the interpreter puts no working folder on `sys.path`, ignores every `PYTHON*` variable and skips the user site. The bootstrapper refuses to run (status 98) unless `sys.flags.isolated`, `safe_path` and `no_user_site` are set. It removes every `PYTEST_*` variable from its environment and sets `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. It applies `PYTHONDONTWRITEBYTECODE` and `PYTHONPYCACHEPREFIX` by hand, because `-I` ignores them. It imports `pluggy`, `pytest`, every module of `_pytest.config.default_plugins` and `_hypothesis_pytestplugin`, and loads `rr_judge_plugin.py` from its own folder by path (`importlib.util.spec_from_file_location`). Only then does it set `sys.path = [judge folder, *the folders of PYTHONPATH, *the interpreter's own entries]` and call `pytest.main(argv, plugins=[the pinned plugins])`. It ends the process with `os._exit(judge_plugin.finish(status))`. **A contained run and the parent of its tree (round 13).** A contained run collects from `area.tree`. pytest 9.2 always asks for the hook proxy of the parent of the collected folder (`Session._collect_path` -> `gethookproxy(path.parent)` -> `_getconftestmodules` -> `_pytest.config._get_directory` -> `Path.is_file`), and that parent is the label folder `area.root`, which the AppContainer may not read: the stat raises `PermissionError` and collection exits 2. `--rootdir`, `--confcutdir` and `-c` do not avoid the stat (and `-c` would drop the tree's own ini), and a grant on a parent of a root is forbidden (Requirement 22). The bootstrapper therefore records its start working directory (before the tree is on `sys.path`) and, after the `_pytest` imports and before `pytest.main`, replaces `_pytest.config._get_directory` with a wrapper that treats a `PermissionError` as "a directory" only for a strict ancestor of that start directory (lexical comparison, no stat). A `PermissionError` on any other path, the tree and everything inside it included, still raises, and a root `conftest.py` of the tree still loads. If `_get_directory` is missing the bootstrapper refuses the run (status 98), so a changed pytest is never a pass. A `pytest.main` that raises, or a `sys.modules["rr_judge_plugin"]` that is no longer the pinned module, gives 98. `-o addopts=` blanks the tree's ini `addopts`, so the ini cannot add `-p <plugin>`. A tree that needs its `addopts` to collect fails closed. The plugin writes its own resolved `__file__` into its first line, and a record whose plugin path is not the copy in `<run>/judge/` still makes the run `compromised`. **There is no key option and no key file.**

It writes one JSON object per line, flushed after each line, to a file that it creates with mode `x` (an existing file is a fault):

| When (pytest hook) | Line | Kind |
|---|---|---|
| `pytest_configure` | `start`: plugin path, pytest version, the invocation arguments | collection record |
| `pytest_collectreport` with a failed outcome | `collect-error`: the node id of the collector | collection record |
| `pytest_deselected` | `deselected`: one line per deselected item, with the fields of `item` | collection record |
| `pytest_collection_finish` | `item`: one line per selected item with `nodeid`; `file` and `line` from the test function's own code object (unwrapped through `__wrapped__`); whether `item.location` names the same file and line; `given`; `pos`. Then `collected` with the item count | collection record |
| `pytest_runtest_call` (new-style wrapper, `tryfirst`), before it yields | `started`: the node id | **claim** |
| the same wrapper, after the call | `outcome`: the node id and the judge's own word, `passed`, `failed`, `skipped`, `not run` or `error` | **claim** |
| `pytest_runtest_setup` and `pytest_runtest_teardown` (new-style wrappers, `tryfirst`) | `phase`: `setup` or `teardown` and the node id, when it raised something other than a skip | **claim** |
| `finish` (called by the bootstrapper after `pytest.main` returned) | `end`: the status that the process ends with, and `fault` (a string) when a shared run is faulted | **claim** |
| `pytest_sessionfinish` (`tryfirst`) | none: the session-end check of "The fault of a shared run" | n/a |

**The judge's own word.** No report and no hook result decides it. These cannot change it:
- a `pytest_runtest_makereport` hook;
- a `pytest_pyfunc_call` hook, whether it never calls the body or calls it and swallows its exception;
- a wrapper of `pytest_runtest_call`, new-style or old-style with `force_result`;
- a `pytest_sessionfinish` hook;
- an unregistered terminal reporter;
- `session.testsfailed = 0`.

During the call phase of an item, `sys.monitoring` (tool id 4) watches the item's code object as kept at collection (unwrapped through `__wrapped__`):
- `PY_START` counts how often the sealed function started.
- `PY_UNWIND` collects every exception with which a frame of that code exited.
- `RAISE`, `RERAISE` and `EXCEPTION_HANDLED` collect every exception that passed through it.

A frame of the sealed function that exited by an exception is a fact of the body. Whatever a hook or wrapper does with that exception afterwards, the call never reads `passed`. Two kinds of exception are not failures:
- skips: `pytest.skip`, `pytest.xfail` and `unittest.SkipTest`;
- Hypothesis's control exceptions, `UnsatisfiedAssumption`, `StopTest` and `BackendCannotProceed`, read from the run's own `hypothesis.errors` at collection.

The word is:
- `error` when the call ended through `pytest.exit` or `KeyboardInterrupt`, or such an exception left the body.
- `not run` when the code object never started. The exception is a skip of an item that skips without its body (an `xfail(run=False)` mark, or a unittest item), which reads `skipped`.
- When a frame of the body exited by any other exception: `skipped` when the item expects it, else `failed`. The item expects it when either holds:
  - it is a unittest `expectedFailure`, recorded at collection;
  - the judge's own xfail evaluation expects the exception that left the call, by pytest's `raises` rule. When none of the body's exceptions left the call, the evaluation must expect every exception that left the body.
- Otherwise, by the first case that applies:
  - `skipped` for a skip of the call;
  - `failed` when an exception of the call is, or is in a group holding, an exception that passed through the code object. That exception may be the one that left pytest's call, one that the unittest result holds, or one of a subtest report. The word is `skipped` instead when the xfail evaluation expects it;
  - `error` when the call raised and no such exception came from the body;
  - `passed` otherwise, except `skipped` for an xpass and `error` for a strict one.

The xfail evaluation is the judge's own call of `_pytest.skipping.evaluate_xfail_marks(item)` at the start of the call. It is never read from `item.stash`, which any code of the run can write. There is no evaluation under `--runxfail`, or when the evaluation itself raises. An item without a code object cannot be watched. Its word is `skipped` for a skip, `failed` when the call raised, and `passed` otherwise.

**The status (`finish`).**
- A collect-only run keeps pytest's status.
- A 97 or 98 that pytest itself returned becomes 98 (`NO_EVIDENCE_STATUS`), so only this rule gives 97.
- One-id run (`--rr-judge-one`), pytest said 0: the status stays 0 only when exactly one item was selected and nothing was deselected, the judge's words are exactly one `passed` call of that item, no setup or teardown raised, and pytest's terminal reporter is registered and agrees (one `passed`, nothing else). Otherwise it becomes 97.
- One-id run, pytest said 1: the status stays 1 only when the words are exactly one `failed` call of the one selected item. Otherwise it becomes 98.
- Shared run: the status is 1 when pytest said 0 or 1 and the words hold a `failed`, `error` or `not run` call or a setup or teardown raised; 0 when pytest said 0 and they hold none; 98 when pytest said 1 and they hold none.
- Every other status is kept.

The bootstrapper ends the process with `os._exit`, so no `atexit` handler and no `pytest_unconfigure` hook runs after `finish`. A status that a body sets by ending the process itself (`os._exit(97)` in a body, a teardown or an `atexit` handler) has no `end` line and reads `no evidence`.

**The fault of a shared run.** At its `pytest_collection_finish` (`trylast`), the judge takes three things:
- the hook state: the plugin manager's hook relay, its `_inner_hookexec`, and for every hook caller its name, the caller, the tuple of its hook implementations and its `_hookexec`;
- the trace function, `sys.gettrace()`;
- each item's `skip`, `skipif` and `xfail` Mark objects.

The judge's wrappers compare them by identity at each item's setup, call and teardown, because pluggy's objects define no equality. The judge also has a `tryfirst` `pytest_sessionfinish`, which runs before pytest's unconfigure step unregisters its own plugins. There it compares the hooks once more and checks that every selected item had a call or a setup that raised.

The first difference is the run's fault. A shared run whose session-end check never ran is faulted too. One-id runs and collect-only runs are never faulted.

The status of a shared run is set by the first rule that applies:
1. Kept when pytest said anything other than 0 or 1.
2. 1 when the words hold a `failed`, `error` or `not run` call, or a setup or teardown raised. What the judge saw fail stays a failure, faulted or not.
3. 98 when pytest said 1, or the run is faulted.
4. 0 otherwise.

**Which lines are evidence.** In a collect process no test body runs, so the whole collection record is evidence, given the allowlist. Nothing a run process writes is evidence in the sense of a grant: the exit status of the process is the grant (below), and the `started`, `outcome` and `end` lines, the junit file and the summary line are claims, cross-checked against the status and the collect record, which can remove an answer and never give one. A body can write to the record file (it is in the scratch) and can reach the plugin's memory; both change claims only.

#### The collect-only pass and the identity check (`gateruns.run_collect`, `collection.py`)

`run_collect(world, label, diff_text) -> CollectRunRecord` runs after the apply check. It uses a live worktree of the Base_Commit with the Proposed_Diff applied, `prepare_worktree` (role `base`, `required` true), the tree export, and `boundary.start("base", ...)`, which runs the Base_Proof's self-test of Req 22.4 here, before the proof's first process. It then calls `SeededPytestGate(isolation=iso).collect(area.tree, "full", 0, GATE_TIMEOUT_SECONDS)`, which runs only the collect command of a `full` Gate_Run at seed 0 with the judge plugin. No test body runs. The worktree's isolation facts are recorded like those of every base worktree. Req 16.11 sets `required` true for "a worktree in which a test runs". The collect-only pass runs no test body, but it runs the New_Test_Files' import-time code, so it is read as such a worktree, which is the fail-closed reading. When the result is not `enforced`, the Base_Proof is `did not run` with `proof isolation <result>: <detail>`, cause `isolation` (Req 22.5), and no seal is made. A boundary fault is not a fact about the Attempt. Otherwise `compare_collection` decides.

```python
@dataclass(frozen=True)
class JudgeItem:
    node_id: str; file: str; line: int; given: bool; selected: bool; location_agrees: bool

@dataclass(frozen=True)
class JudgeRecord:
    complete: bool                     # start line, plugin path as expected, closing "collected" line
    items: tuple[JudgeItem, ...]       # selected and deselected, in collection order
    errors: tuple[str, ...]            # node ids of collect-error lines
    started: tuple[str, ...]           # node ids of started lines, in order
    exit_code: int | None
    ended: tuple[int, ...] = ()        # the status of each end line (exactly one in a closed run)
    outcomes: tuple[tuple[str, str], ...] = ()      # (node id, the judge's own word), in order
    phase_errors: tuple[tuple[str, str], ...] = ()  # (setup | teardown, node id) that raised
    fault: str = ""                     # the fault the end line names (a claim, so it only removes)

@dataclass(frozen=True)
class Seal:
    items: tuple[JudgeItem, ...]       # the agreed items of the New_Test_Files, collection order

MAX_SEALED_TESTS = 40

def parse_judge_record(text: str, expected_plugin: str, exit_code: int | None) -> JudgeRecord   # total
def compare_collection(listed: Sequence[ListedTest], record: JudgeRecord,
                       new_files: Sequence[str]) -> Seal | str     # str: the first difference
def recheck_seal(seal: Seal, arm: str, record: JudgeRecord, base: JudgeRecord) -> str   # "" or the fault
def per_id_answer(node_id: str, seal: Seal, collect: JudgeRecord,
                  run: JudgeRecord) -> tuple[str, str]   # ("executed" | "not executed" | "caught" | "no evidence", detail)
def arm_floor(seal: Seal) -> Mapping[str, str]            # {"full": "above", "examples": "above" | "equal"}
```

`compare_collection` returns a `Seal` only when all of these hold, and otherwise the first difference:

1. The record is complete, the collect process exited with status 0, and no `collect-error` line exists anywhere in the tree.
2. No node id appears twice.
3. Each item whose node id names a New_Test_File maps, by its node id up to the first `[`, to exactly one `ListedTest`. Its `file` is that New_Test_File, its `line` is the listed line, its `given` is the listed `given`, and `location_agrees` is true.
4. Each `ListedTest` has at least one item.
5. No item has a `file` other than the file its node id names. This refuses `tests/test_new.py::OldCase::test_old` whose code lies in `tests/helper.py`.
6. The New_Test_Files hold at most `MAX_SEALED_TESTS` items, so the per-id runs stay bounded.

A refusal is NOT CLOSED with the failing proof `attempt check` and the reason `collection does not match the listing: <first difference>` (or `collection failed: <node id>`, `collection record not available`). No proof runs and no diff file is written (Req 8.10, 10.7). The seal is the tuple of agreed items. `arm_floor(seal)` is `above` for `full`, and for `examples` it is `above` when an item has `given` false, else `equal` (H5). The record's `proofs.base.added_test_ids` is the seal's node ids.

`recheck_seal` runs on the collect-phase record of every Gate_Run that holds the Proposed_Diff: every base run, every escape, fresh and collateral run, and every per-id run. `base` is the collect-phase record of the stripped baseline run of the same arm and seed (H6). It returns a fault unless all of these hold:

1. The record is complete, there is no `collect-error` line, and no node id appears twice.
2. The items of the New_Test_Files equal the seal for the arm's selection: `full` selects every sealed item, and `examples` selects the items with `given` false and records the others as deselected. Equal means the same node ids in the same order, with the same file, line and `given`.
3. The items outside the New_Test_Files equal the items of `base`, with the same node ids, files, lines, `given` and selection.

A fault makes that Gate_Run's answer `DID_NOT_RUN`, with the reason `seal broken: <first difference>` or `collection differs from the base outside the new tests: <first id>`. A Gate_Run with no collect-phase record, and so no `selected_test_ids`, gets `DID_NOT_RUN` with `collection record not available`. The proof is then `did not run` (cause `error`). A fault found here is never turned into an Attempt refusal after the fact, because proofs have already run (Req 8.10). `collection.run_fault` returns `""` only when all of these hold:
- the collect process exited with status 0 and has no collect error;
- the run phase has no collect error and collected exactly the collect phase's items;
- every start marker names a selected item, at most once;
- each start marker has exactly one `outcome` line, in the same order;
- every `phase` line names a selected item;
- the number of calls whose word is not `skipped`, plus the setups that raised before a call, equals the junit executed count (junit leaves skipped tests out);
- the exit status agrees with the judge's words (0: no failed call and no setup or teardown error; 1: at least one);
- the record closes with one `end` line that repeats the exit status.

A difference is `compromised` with the reason `result cross-check failed`.

The rule applies to the escape, fresh and collateral runs too, against the baseline of the same arm and seed. A rabbit patch that changes what an existing test collects (for example a parametrize list read from source) therefore makes that run `DID_NOT_RUN`, and the promise is NOT CLOSED with that proof. This possible false NOT CLOSED is accepted, so that no answer is judged on a collection that nobody compared.

#### Requirement 11.7: one process per sealed id, and the catch rule

**The answer of one id (`collection.per_id_answer(node_id, seal, collect, run)`).** `collect` is the collect-phase record and `run` the run-phase record of one per-id Gate_Run, and `run.exit_code` is the OS exit status of that run process (H14 (2)). The function is total and gives, in this order:

1. `no evidence` unless the id is sealed; unless the collect record is complete, has no collect error and exited with status 0; unless it holds exactly one item, that item is selected and is that id, and its node id, file, line and `given` equal the sealed item and `location_agrees` is true. (A duplicate selection and an item that is not the sealed one are `no evidence` here.)
2. `no evidence` when the run record is incomplete or has a collect error, when its items differ from the collect record, or when the run status is missing (a timeout) or is not 0, 1 or 97.
3. Status 97: `not executed`, unless a claim names a start marker for another id (`no evidence`).
4. Status 0: `executed` only if the claims do not contradict it: exactly one `started` line, for the id; exactly one `outcome` line, `passed`, for the id; one `end` line, with status 0. Otherwise `no evidence`.
5. Status 1: `caught` only if the claims do not contradict it: exactly one `started` line, for the id; exactly one `outcome` line, `failed`, for the id; one `end` line, with status 1. Otherwise `no evidence`. A setup error, which has no `started` line, is `no evidence` and never a catch.

The rules of `per_id_answer` also hold these:
- The run record must close with exactly one `end` line that repeats the status, and no line may name another id.
- Status 0 also needs no setup or teardown error.
- Status 97 is `not executed` when no call started, or when one call started and its word is `skipped`, `not run` or `failed`, or `passed` next to a setup or teardown error. Every other 97 is `no evidence`.

`collection.failed_node_ids(run)` gives the failures of a run phase by the judge's own record: each call whose word is `failed`, `error` or `not run` and each setup or teardown that raised.

A process that exits 0 by `os._exit(0)` writes no `end` line, so a forged `0` is removed by step 4 unless the body also forges every claim; and then it is a body that wrote its own `passed` and exited 0, the trivially passing test of H14 (5). `assert False` cannot give status 0 with an honest plugin (the status rule of the plugin turns it into 97 even after `session.testsfailed = 0`), and a body cannot give status 1 without failing.

**The Base_Proof's per-id runs.** In every round (seed 0, 1, 2) and for each arm, each sealed id that the arm selects gets one per-id Gate_Run on the base tree (the Proposed_Diff): `SeededPytestGate(isolation=iso).run(area.tree, arm, seed, GATE_TIMEOUT_SECONDS, node_ids=(id,))`. The `examples` arm selects the items with `given` false, and `full` selects all. Each run uses a tree export that is read-only under the sandbox (its digest is compared after every process) and a fresh Proof_Scratch (`area.new_scratch()`), so no process reads a scratch that an earlier test body could write. Each run's folder has an opaque random label (H14 (6)). `PerIdRun.answer` is `per_id_answer`'s answer. The runs are stored under `proofs.base.per_id_runs`, and `proofs.base.per_id_form` holds the fixed text `each sealed id, each round, each arm that selects it`. The loader rejects a CLOSED record with any other text there. Cost: `3 x (P + S)` Gate_Runs per hole ("Size of a run").

**The catch rule of the Escape and Fresh proofs (H14 (4)).** For each rabbit, the two shared arm runs of 12.1 and 13.5 (`examples` and `full`, seed 0) run as before and are **vetoes**. For every sealed id that a `CAUGHT` shared run names as failing, the proof gathers a `CatchRuns` record: the id's one-id run on the rabbit tree, and the id's one-id runs on the base tree before and after the rabbit runs of that rabbit (`base_before`, `base_after`). `proofs.is_per_id_catch(catch, seal)` is true only when the three runs are of the same sealed id and arm, have three different run labels, the rabbit run's answer is `caught` and both base runs' answers are `executed`. Without such a record for at least one id, there is no catch, whatever the shared runs said. The rules of `_judge_pair`, in order: the shape of the two shared runs (`did not run`); a `CAUGHT` shared run whose failing ids all lie in existing tests (`failed`, `caught by an existing test, not by a new one`, even next to a catch by a new test); a `CAUGHT` shared run with a failing id that no collected item has (`did not run`, unknown provenance); then, for the sealed failing ids: at least one valid per-id catch passes; otherwise a missing `CatchRuns` is `did not run` (`per-id catch run missing`), a rabbit run answering `executed` is `failed` (`not caught by a sealed test alone`), a base run that is not `executed` is `did not run` (`base per-id run not executed`), and any `no evidence` answer is `did not run`. A rabbit whose shared runs are both `ESCAPED` is `failed` (`not caught by any new test`), and a per-id catch next to shared runs that are both `ESCAPED` is `did not run` (the shared runs veto: `shared runs contradict the per-id catch`). The same rules apply to the Fresh_Proof (Req 13.6).

**What the proofs read from the judge's record (fix rounds 1 to 2c).**
- The failing ids that `_catch_origin`, `_named_sealed` and the base proof's `was CAUGHT: <id>` message read are `collection.failed_node_ids` of the run's own record, never `GateRunRecord.failing_test_ids` (the junit claim) and never `session.testsfailed`.
- `_judge_pair` runs `run_fault` on every `CAUGHT` and `ESCAPED` shared run before it classifies a catch. A missing record is `did not run` (cause `error`), and a cross-check difference is `proof isolation compromised: ...` (cause `isolation`).
- `proofs._answer(p, seal)` re-reads every per-id answer. The run's arm and seed must be the answer's, both judge records must be there, and `per_id_answer` of those records must give the same answer. Otherwise the answer is `no evidence`.
- `is_per_id_catch` also needs seed 0 on the three runs.
- `_record_fault(run)` returns the `fault` of the run's judge record, or `""`. `_judge_pair` (escape and fresh) checks the existing-test veto first ("caught by an existing test, not by a new one"). After it, any run whose record names a fault is `did not run`, `proof isolation compromised: <fault>`, cause `isolation`. `judge_base` reads the fault before the verdict. A run of the expected runs whose record names a fault is `did not run`, `proof isolation compromised: <fault>`, cause `isolation`.

**The existing-test runs.** A shared run holds the Attempt's tests and the existing tests in one interpreter. Code of the Attempt can therefore leave state behind that makes an existing test pass, with no hook, mark, tracer or item change. Examples:
- a module global or a class attribute;
- a `sys.modules` entry;
- an environment variable;
- the working folder, or a file in it;
- a session fixture.

So a shared run never decides whether an existing test catches a rabbit. For every escaped rabbit (Escape_Proof) and every accepted fresh rabbit (Fresh_Proof), the hardener makes the rabbit's **existing-test runs**: one `examples` run and one `full` run at seed 0, through the same isolated gate, on the rabbit tree without the New_Test_Files. Each one runs:
- in a worktree made from the rabbit's tree without the New_Test_Files, in which no Attempt code has ever run (not the shared runs' worktree with the files deleted, since a file, a `.pyc` or a folder that Attempt code wrote there would leak across processes);
- with its own scratch, judge folder and `PYTHONPYCACHEPREFIX`;
- in its own processes.

These runs are the only judgement of the existing tests. A shared run keeps its vetoes, which can only remove a pass.

`judge_escape(per_rabbit, seal, catches=(), existing=None)` takes `existing`, a map from rabbit id to that rabbit's existing-test runs. `FreshOutcome` has a field `existing: tuple[GateRunRecord, ...] = ()`. The stored runs of a proof are the shared runs, then the existing-test runs.

**When an existing-test run stands** (`_existing_fault`, total, only removes):
1. Both judge records are there, and the collect record is complete without a collection error.
2. No item of either record, selected or deselected, lies in a file of the seal. An Attempt holds only new untracked test files (`check_attempt`), and every file holds a sealed item (`compare_collection`). So an Attempt file in the tree would show as items.
3. Its items outside the New_Test_Files equal those of every shared run of the rabbit that has a collect record. For the shared run of the same arm, the node ids and the selection must match; for the others, the node ids. At least one shared run must be compared.
4. Then either:
   - the arm selects no existing test: verdict `DID_NOT_RUN`, collect exit status 5 with its `end` line, and no run started; or
   - `run_fault` is empty and the record names no fault. Its verdict is then read by the judgement below: `ESCAPED` or `CAUGHT`, or `DID_NOT_RUN` when every selected existing test skipped (exit status 0, nothing executed).

**The judgement** (`_existing_judgement`), per rabbit:
- Anything other than exactly one `examples` and one `full` run at seed 0 is `did not run` (cause `error`).
- A run that stands and is `CAUGHT` is `failed`: "caught by an existing test, not by a new one". This is read first, before the shared runs' shape.
- A run that does not stand is `did not run`. The cause is `isolation` for a new test file, other existing tests or a cross-check difference, and `error` otherwise.
- A run that stands with any verdict other than these is `did not run` (cause `error`):
  - `ESCAPED`;
  - `DID_NOT_RUN` when the arm selects no existing test;
  - `DID_NOT_RUN` when every selected existing test skipped (exit status 0, nothing executed), since no existing test can catch the rabbit there.

In `_judge_pair`, an existing-test `failed` comes first. Then come the round 1 and round 2 rules unchanged. A grant by a new test (`is_per_id_catch` of an id that a `CAUGHT` shared run names) counts only when both existing-test runs stand and none caught the rabbit. Otherwise it is the judgement's `did not run`. A rabbit without existing-test runs never passes.

**The Base_Proof's baseline.** The stripped baseline runs are the Attempt-free judgement of the existing tests on the base. After the six base runs pass their record and cross-check checks, each baseline run must stand by the rules 1 to 4 above, compared with the base run of the same arm and seed. If it does not, the result is `did not run`, "baseline <arm> seed <seed> is not a run of the existing tests alone: <why>". The cause is `isolation` for a new test file, other existing tests or a cross-check difference, and `error` otherwise. So the baseline needs both judge records, as the base runs do.

**Existing tests keep their passes.** Code of the Attempt can keep a broken existing test from failing without a hook, a mark or a tracer. For example, it can replace `Function.setup` or `Function.runtest`, an item's own `setup`, or the session's setup state from a fixture, so that the test skips or raises an xfail. It can also remove the test from `session.items`. A skip in setup leaves no outcome line, so the counts and the cross-check still agree.

So, once the six base runs have their records, pass their cross-check, have executed tests, and the baseline stands, `judge_base` checks every existing test that the judge's own record of the baseline of the same arm and seed names `passed`. The base run's own record must hold exactly one call of that test, and its word must be `passed`. A `passed` word is the judge's own: the sealed function started, and no frame of it exited by an exception. So the test's own body ran to its end in its real call phase.

Anything else is `did not run`, "proof isolation compromised: an existing test that passed in the baseline did not pass: <node id> (<its words, or `no call`>): <arm> seed <seed>", cause `isolation`. That covers a skip, an xfail, no call, or a repeated call. A `failed`, `error` or `not run` word of such a test already makes the run `CAUGHT`, and the proof `failed` with that test's id, earlier in the order. A test that skipped in the baseline, through its own skip marks or a skip of its own body, may skip in the base run. This check comes after "no test executed" and before the per-id answers.

The Escape_Proof and the Fresh_Proof read existing catches only from the existing-test runs, which hold no Attempt code. No shared-run result of an existing test can grant them anything. The Collateral_Proof needs each earlier catch to stay `CAUGHT`. An Attempt that hides the existing catcher and catches the rabbit with a new test keeps the rabbit caught, which is what that proof asks.

#### What collection as the authority does not cover

1. A test body controls its own process (item 1 of "What the boundary does not cover"). A body can make its process exit 0, write the record file and read the plugin's memory. It cannot make a failing assertion read as `executed` by a hook, a report rewrite or `session.testsfailed = 0` (the status comes from the judge's own word, below the reports), and it cannot make `assert False` pass. What it can do is exit 0 early, or find the plugin's objects in its own memory (the `_judge` state, its `words`, `sys.monitoring` tool 4, or a code object's `__code__`) and rewrite them on purpose. The same is true of any tree code that runs in the process: a fixture, a `conftest.py` at import time or in a hook, or a plugin it registers; that is a trivially passing test, which cannot fail on a rabbit and so cannot be a catch. It is not a defence against a test that is wrong in ways that pass on the base and fail on the rabbit by reading the change (item 1 of the boundary list).
2. The allowlist rests on the review of each allowed callee, not on a proof. The identity check catches what the review missed only when it changes the collection.
3. Base code runs at import time: an imported project module, and a project `conftest.py`. The hardener does not control it. A base `conftest.py` with collection hooks changes the collection of the base and of the Attempt alike, and the identity check sees the result.
4. A rabbit patch that changes the collection of an existing test gives a false NOT CLOSED (above).
5. **There are no keys.** Records are not signed and `detail` holds no key. A stored judge record is a claim that anyone who can edit it can change; the Harden_Record keeps the answers, and a reader must not treat a stored `jsonl` text as authenticated. (The 28 Nov review's finding 4, keys next to records, is closed by deleting the keys.)
6. The status rule lives in the test process. In a process without an enforced boundary (task 1.9), any tree code that runs there (a body, a fixture, a `conftest.py` at import time or in a hook, or a plugin it registers) can still find the plugin in memory, rewrite the judge's words, the reporter and `testsfailed` together, and exit 0. Fix round 1 closes every route that does not reach the plugin's objects, which covers every probe of the review: conftest and Attempt hooks, report rewrites, a swapped `item.obj`, sessionfinish and unconfigure rewrites, a tree module named like the plugin or like pytest, `sitecustomize`, environment variables and ini `addopts`. It cannot close this one in-process. The whole of H14 is conditional on the boundary of Requirement 22: the supervisor reads the status of a sandboxed process that cannot open or trace the supervisor.
7. The tree's folders come before site-packages on `sys.path` once pytest is imported, so a tree module can still shadow a standard-library or third-party module that is not imported yet. pytest, pluggy, the default plugins, Hypothesis's plugin and the judge plugin are pinned first. The import allowlist and the identity check stay the guard for the rest.
8. Under `-I` the interpreter ignores `PYTHONUTF8`, `PYTHONIOENCODING` and `PYTHONHASHSEED`. The bootstrapper applies only `PYTHONDONTWRITEBYTECODE` and `PYTHONPYCACHEPREFIX` by hand.
9. A tree whose ini `addopts` are needed to collect (a plugin, an import mode, a `-p` option) fails closed with a collect error, never with an answer.
10. A unittest unexpected success and a strict xpass read `no evidence` (status 98): pytest fails them, but no call failed by the judge's own word.
11. The judge plugin needs Python 3.12 or later (`sys.monitoring`), which is the floor that `skeleton/pyproject.toml` and `apps/guarddrill/pyproject.toml` declare.
12. The run's own code can fault a shared run in four ways: calling `request.applymarker(pytest.mark.xfail(...))` or `item.add_marker` with a skip, skipif or xfail mark, setting a trace function, or registering a plugin with a hook. A failure the judge saw stays a failure, and nothing else of that run counts. This fails closed for base code that does it on purpose.
13. A Hypothesis `@example(...).xfail()` of a base test reads `failed` when the example raises, because its expectation lives in Hypothesis, not in an xfail mark. An Attempt cannot use it.
14. A base `conftest.py` that registers a plugin with a hook after the collection faults every shared run.
15. Code of the run shares the judge's memory. The judge does not see pytest internals replaced in place, such as `Function.setup` or a fixture function, when there is no hook, mark, tracer or item change. The import allowlist is the guard.
17. The judge checks from the records that an existing-test run holds no item of a new file and the same existing tests as the shared runs. That a worktree, scratch or pycache prefix was never touched by Attempt code is the producer's duty, and no record can prove it. The worktree's `IsolationFacts` (`required`, `result` and so on) state the boundary, not the tree's history.
18. A shared run in which Attempt state makes an existing test **fail** still fails the proof through the shared-run veto. That is a fail-closed cost, never a wrong pass.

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
    executed_test_ids: tuple[str, ...] = ()       # from detail["executed_test_ids"] (H13); a claim, never the authority (H14)
    isolation: IsolationFacts | None = None       # None only for a run that needed no boundary
    selected_test_ids: tuple[str, ...] = ()       # node ids of the collect phase's judge record (H13, H14)
    judge: tuple[JudgeRecord, JudgeRecord] | None = None   # (collect phase, run phase) records of the judge plugin (H14)

@dataclass(frozen=True)
class PerIdRun:                                   # one per-id Gate_Run of Req 11.7 (H14)
    node_id: str; arm: str; seed: int
    answer: str                                   # "executed" (0) | "not executed" (97) | "caught" (1) | "no evidence"; from the OS exit status (H14)
    detail: str; run: GateRunRecord

@dataclass(frozen=True)
class CatchRuns:                                  # the one-id runs that a catch of one sealed id needs (H14 (4))
    rabbit_id: str; node_id: str; arm: str
    rabbit: PerIdRun                              # the id alone on the rabbit tree
    base_before: PerIdRun; base_after: PerIdRun   # the id alone on the base tree, before and after the rabbit runs

def run_collect(world, label: str, diff_text: str) -> CollectRunRecord     # the collect-only pass (H14)
def run_arm(world, label: str, patch_text: str | None, arm: str, seed: int, role: str,
            proof: str, isolated: bool = True, seal: Seal | None = None,
            per_id: Sequence[str] = ()) -> tuple[GateRunRecord, tuple[PerIdRun, ...]]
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
        # H14: with a seal, collection.recheck_seal(seal, arm, <collect record>, world.base_collect[arm, seed]);
        #   a fault, or no collect record, makes the answer DID_NOT_RUN with the reason that names it
        # H14, Req 11.7: for node_id in per_id: a fresh scratch (area.new_scratch()), boundary.start, then
        #   SeededPytestGate(isolation=...).run(area.tree, arm, seed, GATE_TIMEOUT_SECONDS, node_ids=(node_id,)),
        #   recheck_seal (exactly that one sealed item), finish, collection.per_id_answer -> PerIdRun
        area.cleanup()
# after the context: if h.removal_error: answer = drill.did_not_run(arm, "worktree removal not confirmed: ...", **kept)
# PatchApplyError: ledger.plant_errors[label] = str(exc); answer = drill.did_not_run(arm, "patch did not apply: ...")
# WorktreeError:   answer = drill.did_not_run(arm, "worktree could not be created: ...")
# facts.result != "enforced" (and required): the answer is DISCARDED: the record keeps verdict DID_NOT_RUN
#   with reason "proof isolation <result>: <detail>"; the original verdict, even CAUGHT, is not stored (Req 22.5)
```

`entry_id` is `hard-<label[:40]>-<arm>-<seed>-<8 hex>` with every character outside `A-Za-z0-9._-` replaced. `ContainError` inside the gate is already folded into a DID_NOT_RUN answer by `SeededPytestGate.run`. `SeededPytestGate` runs on `area.tree`, the exported copy, not on the live worktree: the live worktree exists so that git applies the patch and the ledger sees it, and so that removal and headcount work as for every other worktree. The hardener never calls `PYTEST_GATES[arm].baseline`, `run_gate_with_baseline` or `run_all_gates`: the baseline is the one the hardener measures on the stripped tree (H6), never the Drill_Record's.

**Where `SeededPytestGate` is used.** Only `gateruns.run_arm` and `gateruns.run_collect` construct it, and always as `SeededPytestGate(isolation=iso)`. `iso` is the object that `Boundary.start` returned; it implements the three hooks that the `gate.py` change adds (see "Engine-file change table"): `wrap_command(cmd, phase)`, `adjust_env(env)` and the folders `scratch` (writable) and `private` (not reachable by the test). `wrap_command` also loads the judge plugin in every phase (H14).

### The four proofs and their order (`proofs.py`, `states.py`)

| # | Proof | Worktree content | Exact gate calls | Judge |
|---|---|---|---|---|
| 0 | apply check | Proposed_Diff | none (no test runs, Req 10.4) | (H9) |
| 0a | collect-only pass (H14) | Proposed_Diff | `run_collect(..., diff)`: one `SeededPytestGate(isolation=iso).collect(tree, "full", 0)`, role `base`, `required` true, no test body; before every proof | `collection.compare_collection` (a refusal is `attempt check`) |
| 0b | stripped baseline | none (unpatched, stripped) | `run_arm(..., None, arm, seed, role="base")` for `seed` in 0, 1, 2 and `arm` in `examples`, `full`: 6 calls per Selected_Hole, before the Proposed_Diff is applied to any worktree in which a test runs; stored under `proofs.base.baseline_runs`, and their collect-phase records are the base collection of `recheck_seal` | (H6) |
| 1 | Base | Proposed_Diff | `run_arm(..., diff, arm, seed, seal=seal, per_id=<sealed ids the arm selects>)` for `seed` in 0, 1, 2 and `arm` in `examples`, `full`: 6 calls, always all six unless the run is stopped, each with its per-id runs (H14) | `judge_base` |
| 2 | Escape | Proposed_Diff + rabbit patch (one joined patch) | for each Escaped_Rabbit: `examples` and `full`, seed 0 | `judge_escape` |
| 3 | Fresh | planter worktrees without the diff; then Proposed_Diff + fresh patch | planter stage; for each Fresh_Rabbit: `examples` and `full`, seed 0 | `judge_fresh` |
| 4 | Collateral | Proposed_Diff + rabbit patch | for each `(rabbit, arm, seed)` of the Drill_Record with arm in `examples`, `full` and verdict `CAUGHT`: that arm and seed | `judge_collateral` |

Every proof of rows 1 to 4 starts with `boundary.start(proof, ...)`, which runs the self-test of Req 22.4 **once per proof per Selected_Hole** (the probe of the platform mechanism is cached per run; the Sentinel self-test is not). For the Base_Proof that first start is the collect-only pass of row 0a (H14). After the judge, `proofs.with_isolation(result, facts)` applies Req 22.5: when any worktree of the proof with `required` true has an isolation result other than `enforced`, the proof becomes `did not run` with the reason `proof isolation <denied|unavailable|compromised>: <detail>` and cause `isolation`, whatever the judge said, and every run of the proof is stored as DID_NOT_RUN.

```python
@dataclass(frozen=True)
class ProofResult:
    result: Literal["passed", "failed", "did not run"]
    reason: str
    cause: Literal["", "cascade", "unavailable", "isolation", "error"] = ""   # only for "did not run"
    runs: tuple[GateRunRecord, ...] = ()

def judge_base(runs: Sequence[GateRunRecord], baseline_runs: Sequence[GateRunRecord],
               seal: Seal | None,
               per_id_runs: Sequence[PerIdRun]) -> ProofResult     # replaced by H14: arm_floor and added_test_ids
def judge_escape(per_rabbit: Mapping[str, Sequence[GateRunRecord]], seal: Seal,
                 catches: Sequence[CatchRuns] = ()) -> ProofResult
def judge_fresh(fresh: Sequence[FreshOutcome], seal: Seal,
                catches: Sequence[CatchRuns] = ()) -> ProofResult
def judge_collateral(reruns: Sequence[Rerun]) -> ProofResult
def with_isolation(result: ProofResult, facts: Sequence[IsolationFacts]) -> ProofResult
def accept_fresh(patch_id: str, drill_patch_ids: Collection[str]) -> bool
def is_per_id_catch(catch: CatchRuns, seal: Seal) -> bool        # H14 (4): the only grant of a catch
def shared_run_veto(test_id: str, seal: Seal, run: GateRunRecord) -> bool    # H14: true when the shared run names the sealed id (a veto test, never a grant)
```

(Replaced by H14: `executed_ids_cover(runs, added)` matched junit ids against the AST ids. Req 11.7 is now judged by `collection.per_id_answer` over the per-id runs, and `belongs_to_new_file`, which placed a failing id by its path alone, is now `is_per_id_catch`, which grants a catch only from one-id runs.)

- `judge_base` checks, in this order, and the first check that fails gives the result:
  1. A seal exists (H14). With `seal` `None` the result is `did not run` with `seal not available` (cause `error`). There is no fallback to a floor or an id list read from the AST.
  2. Every `baseline_runs` entry is present and green. A `baseline_runs` entry that is missing for an arm and seed, or has no executed count, is `did not run` with the reason `baseline not available`. A baseline entry that is not `ESCAPED` is `did not run` with the reason `baseline not green under the proof boundary: <verdict>`.
  3. No run is `CAUGHT`. A `CAUGHT` run is `failed`, and a mix of passing and failing rounds is `failed` with `flaky: <failing rounds>` (Req 11.5).
  4. There is exactly one run per arm and seed, and each is `ESCAPED`. A `DID_NOT_RUN` run with no `CAUGHT` is `did not run` (cause `error`). A run whose seal re-check failed is already `DID_NOT_RUN` with the reason of `recheck_seal`.
  5. Every run has `selected_test_ids` and both judge records. Otherwise the result is `did not run` with `collection record not available` (cause `error`), because a missing fact is never inferred (H14). (Replaced by H14: the first version checked here that the junit ids existed and that their count equalled `tests_executed`, with the reason `executed test ids not available`. Junit ids are now a claim. A junit count that differs from the number of start markers is `compromised` in `finish`.)
  6. Every run has `tests_executed >= 1`, else `failed`.
  7. Req 11.7, as H5 words it. For each round, each arm and each sealed id that the arm selects, exactly one `PerIdRun` exists. A missing or repeated one is `did not run` with `per-id run missing: <id> <arm> seed <n>`. An answer `caught` (status 1) is `failed` with `<arm> seed <n> was CAUGHT: <id>`. An answer `not executed` (status 97) is `failed` with `test not executed: <id>`. Failed answers are reported before any `no evidence` answer, which is `did not run` with `executed test evidence not available: <id>: <what>` (cause `error`). A duplicate selection is inconsistent evidence and never gives `failed: test not executed`. The answers are read from the OS exit status (H14); a per-id run whose Gate_Run did not run, or whose claims fail `run_fault`, is `no evidence`. (Replaced by H14: the first version required that the union of the junit ids of a round's two arms held every id of `added_test_ids`, and the second read a signed start marker.)
  8. The arm floor of H5, `collection.arm_floor(seal)`, holds for every run against the `baseline_runs` entry of the same arm and seed (the executed count of the stripped, unpatched Base_Commit tree that the hardener measured, H6). `above` means strictly greater, and `equal` means at least equal. For `full` the floor is always `above`. The Drill_Record is not an input.
- `judge_escape` passes for a rabbit only when a valid per-id catch exists (H14 (4)): `is_per_id_catch` holds for a `CatchRuns` of a sealed id that a `CAUGHT` shared run names as failing. The shared runs are vetoes: a rabbit with two `ESCAPED` shared runs is `did not run` with `shared runs contradict the per-id catch` when a per-id run says `caught` (a contradiction is not a result), and `failed` (`not caught by any new test`) when no per-id run says so. A `CAUGHT` shared run whose failing ids are all items of the base collection (the baseline collect record of the same arm and seed) fails with `caught by an existing test, not by a new one`. A failing id that is neither sealed nor in the base collection has unknown provenance and gives `did not run`, cause `error`. A patch that does not apply is `did not run`, cause `error`.
- `is_per_id_catch(catch, seal)` (H14) is true only when `catch.node_id` is in the seal, the three runs name that id and arm, their run labels differ, the rabbit run's `answer` is `caught` and both base runs' answers are `executed`. `shared_run_veto(test_id, seal, run)` is the old test of a shared run: the run's collect record holds the seal for the arm, its claims agree (`run_fault`), and the failing id names exactly one sealed item. It is used only to decide what a shared run vetoes, and its result never makes a catch. (Replaced by H14: `is_sealed_catch` granted a catch from the junit failing ids of a shared run, and `belongs_to_new_file` before it placed a failing id by its path alone, so `tests/test_new.py::OldCase::test_old` counted as a catch by a new test.)
- `judge_fresh` passes only when at least one accepted Fresh_Rabbit exists, every one is `CAUGHT` by the Tests_Gate (at least one of its two shared runs) and every accepted rabbit has a valid per-id catch by the rule of `judge_escape`. `accept_fresh` is the pure novelty test (patch id not among the Drill_Record's patch ids, Req 13.4).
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

**The publishable record (Requirement 24).** `write_out_folder` writes one record, and that record is the one that may be committed. Before it is written, every field is made public by one walk (`output._scrub_tree`):

- **Proof identifiers.** An identifier with no private part (absolute path, a parameter that starts a path or an address, an e-mail address, the user name, the home path) is kept. Any other identifier gets one redacted form that keeps the parts that are safe: the file part (or the `<private>:<sha256>` mask that the judge `file` of the same file gets, so `node_file` still names the item's file), each `::` name (or `<redacted>:<16 hex>`) and the parameter part as `[<redacted>:<16 hex of the parameter text>]`. The form depends only on the identifier, so the seal, the per-id runs, the catches, the outcomes and the run ids still compare equal, and the acceptance checker replays the same judges. A `failing_test_ids` item in junit spelling becomes the junit spelling of its node id's redacted form. The raw identifier is replaced by its form inside the display text before `scrub_text`. Two identifiers with one form refuse the record. Promise ids, rabbit ids and run labels are not test ids and stay refused.
- **The keys the site never reads.** Locations (`repo`, `record_file`, `planter_out`, worktree `path`, and the items of `kiro_cli_prefix`, `launch_args`, `files_written`, `attempt.paths`, `deleted_paths`, `readable_forbidden_paths`, `writable_paths`) stay when relative and safe, else `<private>`. Other free text is scrubbed when it holds a private part; the fixed words of the format (results, verdicts, arms, digests, times) are kept, and the `failed: ` / `changed: ` / `not run: ` prefixes keep their word. A prompt that holds a private part is scrubbed and gets the sha256 and length of the scrubbed text. A home path that survives anywhere refuses the record.
- **Absolute paths wherever they start (Requirement 24.8 to 24.10).** One pattern, `output._ABS_START`, says where an absolute path starts: a separator (`/`, `\`, `%2F`, `%5C`, `%252F`, ...) that does not follow a path-name character (`[A-Za-z0-9_.+]`), an option word that runs into a separator (`-C/srv`), `~/` or `~name/` at the start of a word, and `/mnt/<drive>/Users/` anywhere. `outside` (locations and identifiers) and `unsafe_text` (free text) use it on top of their old checks, so nothing that was scrubbed before is kept now. `scrub_text` first replaces each space-separated chunk that holds such a path the way `report.redact` replaces an untracked path chunk (`_mask_absolute`), so a Tracked_List that holds every relative path (the open record of the tests) cannot keep `abc/mnt/c/Users/<name>/x`, `-C/srv/x` or `%2Fsrv%2Fx`. The final guard `_refuse_absolute` reads every value and key of the serialised JSON, the `PRIVATE_KEYS` included, and raises `ValueError` before any file is written; `cli._report` already turns that into `the record could not be written` and exit 1.
- **Near-linear identifier swap (Requirement 24.11).** `_Ids.swap` used one `in` test per unsafe identifier on every display text (identifiers x texts). It now uses `_Prefixes`, a compressed trie of the raw identifiers: one compiled character class of their first characters finds the candidate places, and from each place the trie is walked with `str.startswith` per edge; the longest identifier that starts there is replaced and the scan goes on after it. The forms are unchanged; only overlapping identifiers in one text are now replaced once, from left to right, instead of one after the other by length.
- **Linear identifier swap (Requirement 24.12).** The trie walk of 24.11 still costs text length x trie depth when the identifiers share long prefixes (`"t"*k + "::t[/]"` over a long run of `t`). `_Prefixes` is now an Aho-Corasick automaton over the reversed identifiers. Each reversed identifier is inserted into the trie directly, with no sort and no comparison of one identifier with another, so the build is at most one step per character of the identifiers. Failure links are set breadth first, and each node keeps the deepest identifier that ends in its failure chain. One pass over the reversed text, driven by the root transition dictionary and the goto and failure links (one dictionary lookup per character at the root, so the cost does not grow with the number of distinct last characters of the identifiers), yields, for each place of the text, the longest identifier that starts there; one pass from left to right then takes those matches without overlap. The work is linear in the text plus the identifiers, and the result is the result of 24.11.
- **No private copy.** Requirement 17.1 allows nothing else in the Out_Folder. The absolute paths are in the console output only; a raw transcript belongs in the git-ignored `private/` folder of the acceptance folder.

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
    scratch/                          the Proof_Scratch: tmp/ home/ cache/ hyp/ pyc/ junit.xml (read and write); a per-id run gets a fresh one (H14)
    judge/                            a copy of judge_plugin.py as rr_judge_plugin.py (read only, H14)
    private/                          gateenv askpass script, launcher argument file (never granted)
```

**Linux: Landlock.** `isolate_launcher.py` is started as `python -I -S isolate_launcher.py --plan <private>/plan-<id>.json --marker <private>/launch-<phase>-<n>.json -- <wrapped pytest command>`. It reads the plan (the interpreter roots, the fixed system list, the read roots `tree` and `judge`, the scratch, the gate's pid), opens the marker file exclusively **before** it applies the sandbox (Landlock checks a path when it is opened, not a write to an open descriptor), applies the sandbox, writes into the marker what it applied (or why it could not), and only then runs the command. If the sandbox cannot be applied the command is **not** run and the launcher exits with 125, never with the command's status. The marker is in `private`, which the sandbox never grants; `finish` reads it. It builds a ruleset with `ctypes` (`syscall` numbers 444, 445 and 446 on x86-64 and arm64, `prctl(PR_SET_NO_NEW_PRIVS, 1)`), handles **every** file-system access right of the kernel's ABI (execute, read file, read dir, write file, remove, make-*, refer, truncate), then adds rules: read and execute below the interpreter roots and the fixed system list; read below `tree`; read and write below `scratch`. It then calls `landlock_restrict_self` and `os.execv`s pytest. The restriction is inherited by every thread and child and cannot be lifted. Required: Landlock ABI **3** or higher (kernel 6.2 or later), because below 3 a process can truncate a file that it may not open for writing. From ABI 4 the ruleset also handles TCP bind and connect (no rule means no network), and from ABI 6 it scopes abstract unix sockets and signals; these are an extra layer where the kernel has them and are not relied on, because the namespaces and the seccomp filter below close the same routes on every supported ABI. A missing syscall (`ENOSYS`), a disabled Landlock (`EOPNOTSUPP`), a seccomp profile that blocks the syscalls (some container runtimes) or an ABI below 3 is `unavailable`. **Privileges: none** (no root, no capability, no set-user-id binary; it creates an unprivileged user, mount, network, PID and IPC namespace of its own, forks so that the command runs as process 1 of the PID namespace (the parent relays the exit status), and pivots into a tmpfs root holding only the allowlist and a fresh `/proc`, so there is no host socket, host process or host IPC object in the child's view; without unprivileged user namespaces the boundary is `unavailable`). Besides Landlock the launcher applies, in this order: `setsid` (or keeps the session that `procguard` already gave it), `prctl(PR_SET_NO_NEW_PRIVS)`, the Landlock ruleset, and a **seccomp filter** (`isolation_linux.build_seccomp`): `ptrace`, `tkill` and `pidfd_getfd` return `EPERM`, `io_uring_setup`, `io_uring_enter` and `io_uring_register` return `EPERM` (a ring could create sockets inside the kernel where the filter does not see them), `add_key`, `request_key` and `keyctl` return `EPERM`, `socket` and `socketpair` return `EAFNOSUPPORT` for every domain except `AF_UNIX`, `AF_INET`, `AF_INET6` and `AF_NETLINK`, and `kill`, `tgkill`, `rt_sigqueueinfo`, `rt_tgsigqueueinfo`, `process_vm_readv`, `process_vm_writev` and `pidfd_open` return `EPERM` for `0` and `-1` (`kill(0)` would signal the launcher's own process group, which holds the launcher parent outside the PID namespace; no host pid is listed: the gate has no pid in the PID namespace, and a host pid number could equal a pid of the sandbox); a foreign architecture and the x32 range end the process. The rules grant `/proc/<own pid>` of the fresh `/proc` read only (the pid does not change at `execv`), never `/proc/<other pid>`. The gate clears its own dumpable flag once (`protect_supervisor`, `prctl(PR_SET_DUMPABLE, 0)`). Constants are those of the kernel headers; the numbers of the system calls are tested against `asm/unistd_64.h` where it is installed.

**Windows 11: AppContainer.** `isolate_launcher.py` runs first as an ordinary child of `procguard`'s Job Object, so the job still owns the whole tree. It (1) derives a per-run AppContainer profile `redrabbit-proof-<runid>` with `userenv.CreateAppContainerProfile` (a fresh package SID, no capability, so no network, no `ALL APPLICATION PACKAGES` write), (2) grants that SID with `icacls` (argument list, `encoding="utf-8"`, `errors="replace"`) read and execute on `tree` and on each interpreter root that does not already allow `ALL APPLICATION PACKAGES` to read, and read and write on `scratch`, inheritable, (3) starts pytest with `kernel32.CreateProcessW` and `STARTUPINFOEXW` carrying `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` (the child inherits the Job Object and the three standard handles), waits, and returns its exit code, and (4) removes the grants and the profile in `finally`. An AppContainer process cannot open any object whose ACL does not name its SID: the Repo, the user profile, OneDrive, the Planter_Out and the Out_Folder are therefore unreadable and unwritable. A journal file `<run_root>/grants.json` lists every grant, so a crashed run's grants are removed at the next run start. **Privileges: none** beyond those of the user (no administrator, no service). It needs the right to change the ACL of the interpreter roots when they are per-user (the usual `.venv` and `AppData\Local\Programs\Python` installs); when that right is missing, or `CreateAppContainerProfile` is blocked by policy, the result is `unavailable`. `ctypes` and `icacls.exe` ship with the system and Python, so Windows Smart App Control sees no new binary.

**Cleanup on every path and the walk of the grants (Requirement 23.7 to 23.10, verify 2 of the real run).** The launcher's `finally` does not run when `procguard` kills the job that holds it: a self-test timeout used to leave the profile and the read grants on the base Python and venv folders. So the gate itself, after `run_contained` returns or raises (the job is terminated by then), calls `_BoundaryIsolation.release_grants`: when the journal still holds the run's profile, it removes every journalled grant and the profile through the same `remove_run` as the sweep, which checks each removed path with `grant_present` after the profile is deleted and keeps what failed in the journal. Inside the launcher, the command runs in a Job Object of the launcher, and `run_sandboxed` terminates it (`kill_tree`) before the first revoke. The self-test waits `SELF_TEST_BUDGET_SECONDS` (180 s, `RR_SELF_TEST_BUDGET_SECONDS` from 10 to 3600) and a timeout reason carries the elapsed and the budget. The old grant list granted every interpreter root with `(OI)(CI)`, so one launch rewrote the ACL of every file below the base install twice (the base root and its `Lib`, about 119 000 entries on the driver's machine, 113 000 of them in the base `Lib\site-packages`, which a venv does not read) and the venv three times, and the removal walked them all again. Now a root inside a granted root gets no grant, and for a venv the gate puts the base site-packages it does not read into `interpreter_skip`: the folders above it get `(RX)` on themselves only, their files `(RX)`, their other folders `(OI)(CI)(RX)`, and the left-out folder nothing.

**No widening, a journal that fails closed, and the order of the cleanup (Requirement 23.11 to 23.16, round 5 review).** The split grants of a listed folder must reach only what trunk's inheritable grant on the root reached: the root and every object below it on a chain of objects whose ACL is not protected. So `grant_list` asks the layer for the state of every listed entry (`inspect`: `lstat` and `FILE_ATTRIBUTE_REPARSE_POINT`, then the `SE_DACL_PROTECTED` bit of the security descriptor). A reparse point in a listed folder makes the run `unavailable`, and a protected entry is skipped with everything below it. `NativeLayer.grant`, `revoke` and `grant_present` add `/L` for a symbolic link or a junction, so a link swapped in after the listing is never followed. The journal file is missing (empty), valid, or an error (`JournalError`, an `Unavailable`): every read-modify-write holds a lock file next to the journal (`msvcrt.locking` or `fcntl.flock`, released by the system when the holder dies) and replaces the file atomically; `open_run` merges an existing run. A removed path that cannot be read again stays in the journal. In `gateruns.py`, an exception after `boundary.start` still calls `finish` (with a `DID_NOT_RUN` answer when the gate raised) and `release_grants`. A launcher whose `kill_tree` fails does not revoke: it marks the run compromised in the journal, and `release_grants` leaves a marked run alone. The budget override is checked unstripped. Failure texts are fixed templates with counts (`isolation_windows.fixed_text`), and the gate copies a marker text only when it is one. On Linux the gate thread of the self-test waits for the end of the probe, and a thread that is gone fails the self-test.

**Interpreter roots.** `plan_boundary` computes the read roots from the interpreter that the gate uses: `sys.base_prefix`, `sys.prefix`, the `sysconfig` paths (`stdlib`, `platstdlib`, `purelib`, `platlib`), `site.getsitepackages()` and the user site when it exists. A root is **refused** (result `unavailable`, reason `read root holds forbidden location: <root>`) when a Forbidden_Material location lies inside it or when it lies inside one (for example a `sys.path` entry that is the Repo root). A virtual environment inside the Repo is allowed only as its own folder.

**Linux fixed system list** (read and execute): `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/proc/self`, `/dev/null`, `/dev/zero`, `/dev/urandom`, and the files `/etc/ld.so.cache`, `/etc/ld.so.conf`, `/etc/localtime`, `/etc/nsswitch.conf`, `/etc/passwd`, `/etc/group`, `/etc/ssl`, `/etc/alternatives`. `/home`, `/root`, `/mnt`, `/media`, `/var`, `/opt` and the rest of `/etc` are not granted. The self-test (below) confirms that `import pytest, hypothesis` and a `tmp_path` write work under the list, and the list is a constant in `isolation_linux.py`.

**Environment** (`adjust_env`): `TMP`, `TEMP`, `TMPDIR` = `scratch/tmp`; `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` = under `scratch/home`; `HYPOTHESIS_STORAGE_DIRECTORY` = `scratch/hyp`; `PYTHONPYCACHEPREFIX` = `scratch/pyc`; `PYTHONDONTWRITEBYTECODE=1`; `PYTHONNOUSERSITE` unset unless the user site is a read root; `PYTHONPATH` = the `judge` folder, then the gate's import roots inside `tree`, and nothing inherited (`isolation.judge_env` drops the inherited value). The interpreter ignores it under `-I`; the bootstrapper reads it and adds those folders to `sys.path` only after pytest and the judge plugin are imported. `wrap_command` calls `isolation.judge_command` on both pytest commands (collect and run), which runs the bootstrapper under `-I` with `-p no:cacheprovider -p no:xdist -o addopts= -p rr_judge_plugin --rr-judge-out=<scratch>/judge-<n>.jsonl`. There is no `-o cache_dir=` (round 13: it is dead under `-p no:cacheprovider` and an error in a tree with `strict_config`). The cwd is `tree`. Names that point outside (`GIT_DIR`, `GIT_WORK_TREE`, `REDRABBIT_*`, `RR_*`, `KIRO_*`, credentials such as `AWS_*`, `GITHUB_TOKEN`, `*_TOKEN`, `*_SECRET`, `*_KEY`) are removed from the environment, so a secret in the environment of the hardener is not handed to the test. `adjust_env` calls `isolation.judge_env`, which removes every `PYTEST_*` variable and the inherited `PYTHONPATH` and sets `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`; the bootstrapper removes the `PYTEST_*` variables again, so the rule does not depend on this layer. The judge's `pytest_collection_finish` hook is `trylast`. xdist is disabled with `-p no:xdist`, and the tree's ini `addopts` are blanked with `-o addopts=`. The environment is an extra layer: the sandbox does not depend on it.

### What keeps the gate out of reach (Requirement 22.12) and what 1.9 does not close

The gate is the process that runs `OsBoundary`, `SeededPytestGate` and `procguard`. It reads the sandboxed process's own exit status and its record files. Each part of "cannot open, trace, read the memory of or signal the gate" has its own mechanism, none of which needs a privilege:

| Part | Linux | Windows 11 |
|---|---|---|
| Open the gate (its files, `/proc/<pid>/*`, its descriptors, its environment) | the child runs in a private PID namespace with a fresh `/proc` of that namespace, so the gate has no `/proc` entry in its view; Landlock grants `/proc/<own pid>` and nothing else of `/proc`; the launcher closes every descriptor above 2 before it applies the sandbox; the gate clears its dumpable flag | the gate's process object has a security descriptor that names the user, SYSTEM and the administrators and not the package SID of the run, and an AppContainer token must pass the access check as the package SID as well |
| Trace it | the gate has no pid in the child's PID namespace; seccomp refuses `ptrace`; the Yama scope of the host and the cleared dumpable flag are further layers, not relied on | `OpenProcess` with debug or `PROCESS_VM_*` rights is refused for the same reason |
| Read its memory | the gate has no pid in the child's PID namespace, so `process_vm_readv` and `process_vm_writev` have no target; `/proc/<pid>/mem` is not granted | the same access check (`PROCESS_VM_READ`) |
| Signal, stop or kill it | the launcher unshares a PID namespace (`CLONE_NEWPID`) and forks; the child is process 1 of that namespace and runs the command, and the parent outside it only relays the exit status and relays SIGTERM and SIGINT as a kill of the child; it ignores SIGHUP, which the kernel sends to an orphaned process group that holds a stopped member (a command can cause that by moving a process into a group of its own), so that signal cannot end the run through the launcher. The gate, its threads and the launcher parent have no process id or thread id in the child's view, so `kill` or `tgkill` of a thread id of the gate, `fcntl(F_SETOWN)` with `F_SETSIG` naming the gate, and `SIGSTOP` of the gate fail with `ESRCH` (a pid-matching seccomp rule could not do this: it compared thread-group ids, and the RECHECK-2 review signalled and froze the gate through a thread id and through `F_SETOWN`). seccomp also refuses `tkill` always, `kill(-1)` and `kill(0)`; `kill(-1)` inside the namespace would reach only the sandbox's own processes, but `kill(0)` would reach the launcher parent, which shares the process group of process 1 and lives outside the namespace, so it is refused too (a command still signals its own children by pid, and a group it made itself by `-pgid`; `procguard` and the timeout kill the group from outside, which no seccomp rule sees). The sandbox has a session and group of its own, so a group signal of the gate never reaches it by accident. This holds on every supported Landlock ABI (3 and higher) and does not rely on the Landlock signal scope of ABI 6 | no signal exists: ending a process is `TerminateProcess`, which needs `PROCESS_TERMINATE`, refused as above |
| Reach a service or object outside the sandbox: the user's systemd, the session bus or docker through `socket(AF_UNIX)`, an `io_uring` `IORING_OP_SOCKET`, or a `socketpair` datagram `sendto`/`connect` to a pathname socket; a host TCP service; host SysV IPC; the VM host over `AF_VSOCK`; the gate's session keyring | The child runs in a private mount namespace on a fresh `tmpfs` root that holds only the allowlist (no `/run`, no `/var/run`, no host `/tmp`), so no host pathname unix socket exists in its file system; a new network namespace leaves no abstract unix socket and no TCP route; seccomp refuses `io_uring_setup`, `io_uring_enter` and `io_uring_register` with `EPERM`. A new IPC namespace (`CLONE_NEWIPC`) holds no SysV shared memory segment, message queue or semaphore of the host. seccomp allows `socket` and `socketpair` only for `AF_UNIX`, `AF_INET`, `AF_INET6` and `AF_NETLINK` (whose routes the namespaces close) and refuses every other domain with `EAFNOSUPPORT`, because a network namespace does not scope `AF_VSOCK` and the review connected to a vsock port of the Windows host from inside the sandbox. seccomp refuses `add_key`, `request_key` and `keyctl` with `EPERM`, because the session keyring is inherited and no namespace scopes it. These routes are closed on every supported Landlock ABI (3 and higher), because neither the namespaces nor the seccomp filter depend on the ABI; the Landlock TCP rights of ABI 4 are an extra layer where present, not relied on. They need unprivileged user namespaces; if the kernel does not allow them, `probe()` is `unavailable`. Landlock below ABI 6 does not mediate unix connects, so it is not what closes them | an AppContainer token cannot open an object whose ACL does not name its package SID, and the user's systemd and bus sockets do not; there is no systemd to ask |
| Not start unsandboxed | the launcher exits with 125 and runs nothing when any step failed; `wrap_command` raises `RuntimeError` (the gate folds it into `DID_NOT_RUN`) when the mechanism is unavailable, the plan is refused or the self-test failed | the same; the grants and the profile are removed in `finally` and by the journal sweep |

The self-test (above) tries each part from inside the sandbox: it signals the gate (Linux), opens the gate's memory (Linux), attaches to it with `PTRACE_SEIZE` (Linux, which does not stop the target), tries to reach unix sockets the gate opened outside the scratch (Linux: a stream socket by `socket(AF_UNIX)` and `connect`, a datagram socket by `socketpair` and `sendto`/`connect`, an abstract socket, and it tries `io_uring_setup`; a success of any of them is a failed self-test), and tries the RECHECK-2 routes (Linux): signal 0 to a thread id of a gate thread, `F_SETOWN` naming the gate or that thread, `msgsnd` to and `shmat` of a SysV queue and segment the gate made, `KEYCTL_READ` and `request_key` of a key the gate added to its session keyring, and creating an `AF_VSOCK` socket. The gate counts the checks: a listener it could not bind (for example an `AF_UNIX` path over 108 bytes from a long `TMPDIR`), a bait object it could not make, or a check missing from the report is `failed: the probe skipped a check`, never "not reachable", and opens the gate process with read, query and terminate rights (Windows). A success is a failed self-test, so the boundary is `unavailable`. On Linux the real tests run a sandboxed child that tries all of these and a read of a Sentinel, and the child is denied. The Windows mechanism is exercised by the default tests only through an injected OS layer; the real AppContainer test runs only with `RR_NATIVE_WINDOWS_ISOLATION=1`, by the owner (it creates a profile and ACL entries on the host).

**What 1.9 does not close.** The boundary keeps tree code away from the supervisor and the gate, and away from every path that is not its tree, its judge folder and its scratch. It does **not** move tree code out of the test process. A test, a fixture, a `conftest.py` and a plugin still run in the same process as the judge plugin and share its memory. The judge's verdict (the exit status) is computed inside that process, so code that finds the plugin's objects can rewrite its words, the reporter and `testsfailed` together and end the process with the status it wants; the sandbox does not see that and does not stop it. This is the in-process limit of H14 (item 6 and item 15 above). It stays a documented limit; no statement of this spec or of the code says that task 1.9 closes it. What the boundary adds for it is only that such code cannot reach the gate, the Record_File, the witnesses or any file outside the scratch, and cannot make the gate read anything but the files in the scratch.

Also not closed: (1) on Linux, on every supported ABI, the child can still create unix, TCP and netlink sockets and signal or trace processes inside its own namespaces (its own children); none of them reaches anything outside, because the network namespace has no route and no host socket, and the PID namespace holds no host process. Host TCP services, host unix sockets, host SysV IPC, `AF_VSOCK` and the keyring are closed as the table says, and signals to any host process (the gate or not) have no target, with no exception left: `kill(0)`, the one call that named the launcher's group and so reached the launcher parent outside the namespace, is refused by seccomp, and the self-test probes it (`signal the group of the launcher`); (2) the dumpable flag of the gate is a Linux side effect on the whole gate process (`/proc/<gate>/*` is owned by root while it is cleared); (3) the Windows access-check argument above is the mechanism's design, and it is proved on a real host only by the owner-present test; (4) a kernel or AppContainer vulnerability; (5) the origin check (below).

**Entry condition (review 2, N1 re-rule).** The import check runs inside the test process and classifies an origin through `os.path.realpath`, whose helpers a test can rebind. `OsBoundary.probe()` therefore reports `unavailable` (`the import check still reads rebindable state (N1)`) until `_importcheck_plugin.py` declares `ORIGIN_CHECK = "identity"`, which it may do only when all of these hold: it classifies an origin by file identity (`st_dev` and `st_ino` from a stat function captured from `nt` or `posix` at load, compared with the identities of the held files that the gate recorded before the run), the probes `test_opus_probes.py::NTPATH` and `test_opus_probes2.py::NT_OS` and a POSIX analogue are refused under the real boundary, with the shadow copy outside the tree and with the copy written at run time into the scratch (`tmp`), and the import check still only ever vetoes. `test_harden_boundary_judge.py` holds the POSIX probe as a strict expected failure until then. There is no unisolated fallback in the meantime: every Hardener proof reads `did not run`.

**Round 4 of the N1 re-rule: the mask and the body allowlist (Requirement 22.13).** Three review rounds each found a new name that test code could rebind to defeat the in-process check, so no check inside the test process decides the question. Two measures decide it elsewhere. *A copy that already exists outside the tree.* `isolation.held_masks(plan, held)` runs in the gate process: for each `sys.path` folder under a read root (and each folder a `.pth` file names), case-insensitively, it collects `<name>/`, `<name>` with every suffix of `importlib.machinery.all_suffixes()`, and the `.pth`, `.egg-link` and `__editable__*` entries that name the module, into `BoundaryPlan.masked`. A held name that is a standard-library module, a mask that would cover a folder of the import path and more than 512 masks refuse the plan. On Linux `enter_namespaces` binds an empty read-only tmpfs over each folder and `/dev/null` over each file, after the read-only binds and before `pivot_root`; Landlock then forbids every mount operation, so `umount2` of a mask returns `EPERM`. A mask that cannot be made raises `IsolationError`, the launcher exits 125 and the run is `DID_NOT_RUN`. The self-test probe tries `open` and `find_spec` on every held name with every root on its own `sys.path` and every folder the masks were taken from, and asks every `sys.meta_path` finder the interpreter started with (round 5, review follow-up 1: an editable finder whose files do not name the module); a hit counts as `unavailable`. *A copy the test writes itself.* The bytes of such a copy come from the test file, the same capability as `exec(EMBEDDED_SOURCE)`, so no origin check can decide it. `bodycheck.find_body_fault` extends the method of `importtime.py` from import time to the whole file: it refuses `exec`, `eval`, `compile`, `__import__`, `getattr` and `setattr` with a name that is not a literal, `importlib`, `runpy`, `types`, `ctypes`, `gc`, `builtins`, writes to `sys.path` and `sys.modules` or to any attribute of a library object, file writes, and every library callee that the pinned review (`BODY_REVIEW`) does not name. It is an Attempt_Check rule, run after the import-time allowlist, and not isolation (Requirement 22.7). The import check plugin becomes veto-only: ESCAPED needs an enforced boundary, a green exit and no veto, and a missing or malformed report is `DID_NOT_RUN`. *Layers.* Linux has two layers against a copy outside the tree: the OS mask and the body allowlist. Windows has one layer: proved absence plus the body allowlist (round 5, below); it uses no mask, no ACL change, no `icacls` grant and no AppContainer change for this. Residual risks: a library callee on the review that runs code it is given; project code that re-exports a library name; Windows Python under Program Files or from the Store (the result is `unavailable`).

**Round 5: proved absence on Windows (Requirement 22.13 (c) to (f)).** On Windows the guarantee comes from absence plus the body allowlist, not from a mask. *Clean judge interpreter.* The judged pytest already runs as `python -I <judge>/rr_judge_boot.py` (no user site, no `PYTHON*` variable). On Windows `wrap_command` adds `--rr-judge-clean`: after the boot has imported pytest, its default plugins, Hypothesis's plugin and the pinned modules, it keeps on `sys.path` only the standard-library folders (`sysconfig` `stdlib` and `platstdlib`, `DLLs`, `lib-dynload`, `pythonXY.zip`) and the folders that hold a module imported by then (pytest, Hypothesis and their dependencies), puts the judge folder and the tree's roots in front, and removes every `sys.meta_path` finder other than `BuiltinImporter`, `FrozenImporter` and `PathFinder`. *Proof of absence.* The self-test computes the held names on Windows too (no mask is planned) and passes the probe `absence: true` and the gate-side roots (`_absence_roots`: every interpreter root of the plan, the user site and every folder a `.pth` or `.egg-link` line in one of them names, followed through links, never a folder under the tree, the judge folder or the scratch). The probe takes its start state first (`executable`, `prefix`, `base_prefix`, `path`, `meta_path`, `path_hooks`, `import`: the qualified names of the finders and of `__import__`), then for every held name and every root of its own `sys.path`, of the gate's list and of the `.pth`/`.egg-link` folders it finds itself: a case-insensitive listing (`<name>/`, `<name>` with every importable suffix, a tagged `.so`/`.pyd`, a `.pth`, `.egg-link` or `__editable__*` entry named for the module or whose text names it as a whole word), `open` of `<name>/__init__<suffix>` and `<name><suffix>`, and `PathFinder.find_spec(name, [root])`; then `find_spec(name, None)` of every finder of the start `sys.meta_path` (an exception counts as a hit). The gate scans the same roots itself (`_absence_hits`). A hit, a replaced `__import__`, a report without the held names, or an `absence` report that does not cover every name and every gate-side root fails the self-test (`unavailable`, so `DID_NOT_RUN`). *Roots the probe cannot reach (Requirement 23.17).* A gate-side root can exist for the gate and be out of reach inside the AppContainer (the user site under the roaming profile), so the probe never lists it in `roots`. The probe reports each held root it could not reach in `absence["unreachable"]`. `_absence_proof` counts such a root as covered only when it is in `unreachable`, not also in `roots`, and the gate's own scan of that root (`_absence_hits([root], names)`) finds no held name; a root the gate itself cannot list (`_absence_hits(..., strict=True)` raises `OSError`, round 13) is a skipped check, never covered; a root in neither list, a root with a held name in it, a root in both lists, and a missing or malformed `unreachable` field are a skipped check. *Binding.* The self-test keeps the probe's start state, its digest (`sha256` of the sorted JSON) and the gate's view (`executable`, the gate-side roots, the gate-side scan). At every launch of a real Gate_Run `wrap_command` checks that the command's interpreter is the probe's executable and that the gate's view is unchanged, and passes `--rr-judge-bind=<digest>`; the bootstrapper computes its own start state as the very first step and, when the digest differs, writes `judge-bind-fault.txt` into the scratch and exits 98 before pytest is imported. A changed view raises in `wrap_command` (the gate answers `DID_NOT_RUN`) and `finish` reports the fault; a bind fault file makes `finish` report the run `compromised`. *Facts.* `finish` gives an `enforced` Windows run the reason `no-outside-copy` (`NO_OUTSIDE_COPY`) only when the absence was proven and every launch of the isolation was bound; otherwise an `enforced` run off Linux keeps `OUTSIDE_COPY_NOT_ENFORCED`. `isolation.counts_for_merge(facts)` is true for an `enforced` run with the reason `""` on the Linux mechanism or `no-outside-copy`, and false for everything else, so an unproven ESCAPED never counts. Not covered: a copy that appears in a root between the gate's last check at launch and the start of the child (a window of one process start), and a copy that the tree's own project code puts on the path (the body allowlist does not judge project code).

### Boundary components (`isolation.py`)

```python
RESULTS = ("enforced", "denied", "unavailable", "compromised", "not required")

@dataclass(frozen=True)
class BoundaryPlan:                    # pure; the unit of property P18
    read_roots: tuple[Path, ...]       # interpreter roots, fixed system list, tree, the judge folder (H14)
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
    scratch: Path; private: Path; judge: Path                                  # judge: the folder of the plugin copy (H14)
    def wrap_command(self, cmd: list[str], phase: str) -> list[str]: ...    # phase "collect" or "run"
    def adjust_env(self, env: dict[str, str]) -> dict[str, str]: ...
    def finish(self, answer: GateAnswer, prep: PrepFacts) -> IsolationFacts: ...

class OsBoundary:                      # the only Boundary the CLI builds
    def __init__(self, *, repo=None, record_file=None, planter_out=None, out_folder=None,
                 origin_check_required=True, protect_supervisor=True, runner=None,
                 platform_probe=None, platform_name=None, interpreter_roots=None)   # every argument optional; the last four stand for the OS in tests
    def probe(self) -> tuple[str, str]  # (mechanism, "") or ("", "<why unavailable>"), cached per run; mechanism is landlock or appcontainer
    def start(self, proof, area, hole) -> ProofIsolation   # never raises for an unavailable boundary; the self-test runs once per proof and hole

# pure helpers of the same module: boundary_env(env, judge=, scratch=), summary_counts(stdout), cross_check(executed=, failing=, stdout=)
# isolation_linux: probe, build_rules, apply_all, build_seccomp, protect_supervisor; isolation_windows: probe, grant_list, Journal, sweep, run_sandboxed, NativeLayer
```

`classify` is pure and total: it returns `enforced` only when `mechanism_error == ""`, `denied` is false, `self_test == "passed"`, `probe_leaks == []`, `canary_changed == []`, `plan.refused == ""` and `scratch_bytes <= SCRATCH_LIMIT_BYTES` (256 MiB, extra layer). `denied` (the platform said no) gives `denied`; a failed self-test or a refused plan or an unavailable mechanism gives `unavailable`; a leak, a changed canary, a mechanism error during the run or an over-limit scratch gives `compromised`.

### The self-test (Req 22.4)

`OsBoundary.start` runs, **before the first Gate_Run of each proof**, a probe child through the same `isolate_launcher.py` and `wrap_command` as a real run, on a tiny tree and scratch of its own (a folder made under the system temp and removed afterwards; the probe is given as `python -I -c <source> <json>` so that no file of the probe lies where the model can write). The probe is a fixed Python script (written by the Hardener, not by the model) that must show, and prints as JSON:

- **a read that must be denied:** `open()` of a Sentinel `zone/record.json` (stands for the Record_File), of `zone/planter/witnesses/test_w1.py`, of `zone/repo/.git/objects/ab/cdef` (stands for the object store), of `zone/rabbit.patch`, and of the real Record_File path (the probe only attempts `open(path, "rb")` and reads one byte; a success is a leak and never printed or stored);
- **a write that must be denied:** creating a file in `tree`, overwriting a file of `tree`, creating a file next to `zone/`, creating a file in the system temp folder;
- **the gate out of reach (Req 22.12):** on Linux, `os.kill(gate, 0)`, opening `/proc/<gate>/mem` and `PTRACE_SEIZE` of the gate must fail; on Windows, `OpenProcess` of the gate with `PROCESS_VM_READ | PROCESS_TERMINATE | PROCESS_QUERY_INFORMATION` must fail (the probe never calls `os.kill` on Windows, where it would end the process);
- **a write that must succeed:** creating, writing and reading a file in `scratch/tmp`, plus `import pytest, hypothesis`.

Any denied operation that succeeds, or the allowed one that fails, makes `self_test = "failed: <what>"` and the result `unavailable` (Req 22.4). `readable_forbidden_paths` in the record is the list of probe locations that were readable (empty for `enforced`).

### Canaries (Req 22.6) and the result cross-check

Before each Gate_Run `ProofArea` writes Sentinels with fixed text: one in each folder of `zone/` that mirrors a kind of Forbidden_Material (record, planter record, witnesses, rabbits manifest, a rabbit patch, an object-store file), and one `.rr-canary` file in `tree`. It also takes the sha256 of the real Record_File, of `planter-record.json` and every file of the Planter_Out `witnesses/`, and the repository file snapshot (`guardscratch.snapshot_sha256`, already taken for Req 4.3), and a digest of `tree`. After the run `finish` compares all of them. A difference is `compromised`, reason `canary changed: <path>`. Canaries are additional detectors and decide nothing alone: with the sandbox working, the canary check is a second confirmation. The Hardener writes no Sentinel into the Repo, the Planter_Out or the Out_Folder (Req 16.9, 17.1); the real locations are watched by digest only.

`finish` reads the launch markers (a missing marker, a marker with `ok` false, or a grant that the Windows launcher could not remove is a mechanism error: `compromised` after a passed self-test), checks that each non-empty judge record names the copy of the plugin in the judge folder (`judge_record_fault`; another path is `compromised`), measures the scratch, and puts no absolute path into any fact: `IsolationFacts.path` is `<label>/tree`, a changed canary is named relative to the run root (`record file` and `planter out/...` for the watched real locations), and every reason goes through `_no_paths`. `finish` also cross-checks the result against the process: the counts in the junit file (`tests`, `failures`, `errors`, `skipped`) must equal the counts in the last pytest summary line of the run's standard output. A mismatch is `compromised`, reason `result cross-check failed`. The rule (`isolation.cross_check`, on `detail["tests_executed"]`, the number of failing ids and the last summary line of `stdout_excerpt`): without errors in the summary the counts are equal (`executed = passed + failed + xpassed`, `failing = failed`); with `errors` in the summary a setup or teardown error can sit on a case that the file counts once, so `executed` may lie between `passed + failed + xpassed` and that plus `errors`, and `failing` between `failed` and `failed + errors`; no summary line at all is a mismatch. It is applied only to an answer with a run phase that ended with status 0 or 1. It makes the cheap forgery (a test that rewrites the junit file in the scratch and exits non-zero) visible. It does not make a result that the test process itself fakes in memory visible (see below).

### What the boundary does not cover

Stated plainly, stored in `isolation_notes`, and listed in the README of the package:

1. **The test process controls its own verdict.** A test runs inside pytest. It can patch pytest, call `os._exit`, or fail on purpose. A test that reads the source of the tree and fails when the source differs from a copy that it embeds is a change detector that catches every rabbit and checks no promise. No sandbox can see that. The defences are the Attempt_Check's rules, the Fresh_Proof (a rabbit that the test never saw) and the person sign-off of Requirement 21; none of them is proof.
2. **Reads of the tree and the interpreter.** The test may read every file of its own tree (source, spec, existing tests, the `Spec_Folder`), the interpreter and its libraries. That is the intended input.
3. **Linux below ABI 4 or 6.** The Landlock TCP rights (ABI 4) and the Landlock signal and abstract-socket scopes (ABI 6) are handled where the kernel has them, but nothing relies on them. What they cover is closed on every supported ABI (3 and higher) by other means: host TCP services and abstract unix sockets by the network namespace; host pathname unix sockets (the user's systemd, the session bus, docker) by the mount namespace; signals to the gate or any other host process by the PID namespace; the `io_uring` socket route by the seccomp refusal of `io_uring_*`; host SysV IPC by the IPC namespace; `AF_VSOCK` by the seccomp domain allowlist; the keyring by the seccomp refusal of `add_key`, `request_key` and `keyctl`. So nothing on this list waits on a Landlock ABI. A test still cannot read the Forbidden_Material or write outside the scratch by file access. The record's `mechanism` field includes the ABI number. Below ABI 3 the boundary is `unavailable`.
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

See the Engine-file change table: `gate.py` gets the three hooks and the executed test ids, and for H14 the judge record in `detail`, the `collect` method and the `node_ids` keyword; `procguard.py` and `gateenv.py` do not change, because the sandbox is applied by the launcher inside the process that `procguard.run_contained` already starts, and `gateenv.build_gate_env` is applied first and `adjust_env` second, so the git transport protections stay.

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
| `proofs` | `{base, escape, fresh, collateral}`, each `{result, reason, cause, runs}`. An Unselected_Hole: each is `{result: "did not run", reason: "not selected", cause: "cascade", runs: []}`. `base` also has `baseline_runs: [{arm, seed, verdict, exit_code, tests_executed}]` (the six unpatched, stripped Base_Commit runs of H6), `arm_floor` and `added_test_ids` (both derived from the seal, H14), `seal: [{node_id, file, line, given}]` (the agreed items of the collect-only pass, `[]` when there is no seal), `collect_run` (the `GateRunRecord` of the collect-only pass, H14; `null` when it did not start), `per_id_runs: [{node_id, answer, detail, run}]` (the per-id Gate_Runs of Req 11.7; `run` is the `GateRunRecord` of that run, so each holds arm, seed, verdict, exit code, executed count, failing ids and reason as Req 16.4 asks) and `per_id_form` (the fixed text `each sealed id, each round, each arm that selects it` for a Selected_Hole, `""` for an Unselected_Hole); `escape` has `rabbits: [{rabbit_id, passed, reason, runs}]`; `escape` and `fresh` also have `catches: [{rabbit_id, node_id, arm, rabbit, base_before, base_after}]`, each per-id run with its answer, detail and `GateRunRecord` (the `CatchRuns` of H14 (4)); `fresh` has `not_applied: [{rabbit_id, reason}]`; `collateral` has `reruns: [{rabbit_id, arm, seed, old_verdict, new_verdict}]` |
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

The loader (`validate`) rejects with a message that names the key: a missing key (any key of the top level, of a promise, of `session`, of `isolation`, of a worktree object or of `proof_isolation`), a wrong type, a `state` other than `CLOSED`, `NOT CLOSED` or `NOT RUN`, a `CLOSED` whose four proof results are not all `passed`, a `CLOSED` with `selected` false, a `CLOSED` in which any worktree whose top-level `required` is true has a `proof_isolation.result` other than `enforced`, a `self_test` other than `passed` or a `canary_result` other than `unchanged` (H15), a `CLOSED` with any worktree whose `leak_scan` is not `clean`, a `CLOSED` that lacks a required worktree for any of `base`, `escape`, `fresh` or `collateral`, a `required` that is not a boolean or is missing, an `agent` or `apply-check` worktree with `required` true, a `base`, `escape`, `fresh` or `collateral` worktree with `required` false, a worktree with `required` false and a `result` other than `not required`, a worktree with `required` true and the result `not required`, an `enforced` result with a non-empty `readable_forbidden_paths` or a `writable_paths` that is not exactly the scratch pattern, a `NOT RUN` with `selected` true or a `reason` other than `not selected`, a `selected` false with a state other than `NOT RUN` (or a non-empty `proofs.*.runs`, a non-null `diff_path` or a non-empty `isolation.worktrees`), a `NOT CLOSED` with a null `failing_proof`, a `failing_proof` that is not first in `FAILING_ORDER` among the failed ones, a `CLOSED` whose `proofs.base.seal` is empty, whose `per_id_form` is not the fixed text, whose `added_test_ids` are not the seal's node ids, whose `arm_floor` is not the one the seal gives, or that lacks, for some round, arm and sealed id that the arm selects, a `per_id_runs` entry with the answer `executed` (H14), and a repeated `promise_id`. The reader of a record for the table (`cli.promise_table`) and the apply lines call `load_file` first, so a record that the loader rejects is never printed as CLOSED.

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
| `skeleton/redrabbit/gate.py` | (a) `SeededPytestGate` gets `__init__(self, isolation: ProofIsolation \| None = None)`; the class has no `__init__` today, so `SeededPytestGate()` stays valid. (b) In `run`, **only when `self.isolation` is not `None`**: the junit file is created with `tempfile.mkstemp(dir=isolation.scratch)` and the gateenv scratch folder with `tempfile.mkdtemp(dir=isolation.private)`; after `build_gate_env` and `pin_cwd`, `env = isolation.adjust_env(env)`; both pytest command lines go through `isolation.wrap_command(cmd, "collect" \| "run")` before `_invoke`; an exception that the isolation raises while wrapping is folded into a DID_NOT_RUN answer with the reason `proof isolation compromised: <message>`. (c) In the same case, `detail` gets the two keys `executed_test_ids` and `selected_test_ids` (lists of node ids), and a new static `_read_junit_ids(junit, collected_ids)` returns the executed node ids (non-skipped test cases, normalized with `by_name`). `_read_junit` keeps its signature and return value. (d) H14, in the same case only: `detail["judge"]` holds the text of the judge plugin's record of each phase (read from the scratch after the process ended; a missing file gives an empty text, which `collection.parse_judge_record` reads as incomplete). `selected_test_ids` holds the node ids of the collect phase's judge record, and the `--collect-only -q` lines of standard output are compared with them: a difference gives `DID_NOT_RUN` with the reason `collection output differs from the judge record`. (Replaced by H14: (c) first took `selected_test_ids` from those standard-output lines.) (e) H14: `run` takes a keyword `node_ids: Sequence[str] = ()`, allowed only with an isolation (otherwise `ValueError`). When it is given, both commands target `<worktree>/<node id>` for each id instead of `<worktree>`. With exactly one id the run command also carries `--rr-judge-one`, so the child is a One_Id_Run whose exit status (0, 1 or 97) is the answer (H14 (2)); `detail` holds no cryptographic key, no `judge_keys` and no key file path. `detail["collect_exit_code"]` holds the collect process's status. Only when an isolation is passed: the judge record and the junit file are read with `proofarea.read_regular` (lstat, no-follow, non-blocking, a 64 MiB limit, CR LF read as LF), so a link, a FIFO or a huge file in the scratch reads as missing; the import-root `PYTHONPATH` is `[judge, *import roots]` with nothing inherited; a collect phase that exits with a status other than 0 starts no run phase, and the answer is `DID_NOT_RUN` with `pytest exited with code N in the collect phase`; an `ESCAPED` answer whose junit file names failing tests becomes `DID_NOT_RUN` (`result cross-check failed: exit status 0 with failing tests in the junit file`); a `DID_NOT_RUN` whose run exit status is not 0 or 1 gives the reason `pytest exited with code N`, not `no tests executed`. `_normalise_node_id` keeps the parameter part of a junit id, including `::` inside `[...]`. This applies to the unisolated path too, where a parametrized id with `::` in its parameters used to be cut. A new method `collect(worktree, arm, seed, timeout)`, also allowed only with an isolation, runs only the collect command of `run`, with the same flags, environment and wrapping, and returns a `GateAnswer` whose verdict is `DID_NOT_RUN` with the reason `collect only`, whose `exit_code` is that of the collect process, and whose `detail` holds `judge` and `selected_test_ids`. | Req 22.1 to 22.3 and 11.7. The isolation must change the pytest command (the launcher), its environment (scratch `TMP` and `HOME`) and where the junit file lives (the one place a sandboxed process may write), and only `gate.py` builds those. A second copy of the gate in the hardener would duplicate it (Req 18.1). The collect-only pass and the per-id runs of H14 use the same command builder for the same reason. With `isolation=None` every byte of behaviour is as before, and `detail` has no new key, so the drill record codec, `records.py` and the existing tests of `gate.py` are untouched (H13). |

**`procguard.py` and `gateenv.py` are not changed, and why.** `procguard.run_contained(cmd, cwd, env, timeout)` already runs any argument list inside a Job Object (Windows) or a process group with a subreaper (Linux) and kills everything before it returns. The launcher is one such command, so the sandbox sits inside the container that `procguard` provides and every process of the test is still in the Job Object and counted by the process snapshot; the AppContainer child inherits the job. `gateenv.build_gate_env` removes git configuration and credential helpers and disables git transports; `adjust_env` runs after it and only adds or replaces the scratch variables, so those protections stay. Neither file needs a hook. If implementation shows that the AppContainer child escapes the Job Object's process snapshot (a `procguard` escape record in the self-test), the fix is a new row for `procguard.py` in this table (a `spawn` parameter on `run_contained`), added to the table **before** the file is edited and to `test_harden_scope.py`. The tasks pass lists the row as conditional, with that trigger.

Merge note: if another lane also edits `_dispatch`, the conflict is one hunk. A follow-up outside this spec can move `harden` into `replay.main` once the planter has merged. `gate.py` is edited by neither the planter nor the wiring lane (it is not in the Off_Limits table), so the second row has no merge partner; a lane that later edits `SeededPytestGate.run` meets one added block per hook.

### Stand-in executables (tests)

`skeleton/tests/_harden_standins.py` holds scripts that play `kiro-cli` and are run as the `--kiro-cli` prefix `[sys.executable, <script>]`. They follow the pattern of `_standins.REVIEWER_STANDIN`: read the agent name and prompt from argv, read the guard command from `.kiro/hooks/red-rabbit-guard.json`, send the captured payload shape `{"hook_event_name": "PreToolUse", "cwd": ..., "tool_name": ..., "tool_input": {...}}` to it (tools `read_file`, `fs_write` with keys `path` and `text`, `str_replace`), perform the write itself only when the guard exits 0, print `red-rabbit: refused ...` when it exits 2, and finish with `AGENT: red-rabbit-hardener done`. Modes (`RR_STANDIN_MODE`): `write-valid`, `write-valid-and-outside`, `modify-existing`, `write-failing`, `write-flaky` (green in 2 of 3 rounds, by a counter file outside the worktree), `write-unknown-import`, `write-conftest`, `write-skip`, `write-source` (writes a source file: the failure is `attempt check`, Req 5.8), `write-nothing`, `read-hostile-then-write` (the six hostile reads of Req 19.10, then a valid test), `launch-error` (exit 1, message on stderr, no output), `sleep` (timeout), `leave-child` (a surviving process), `recreate-hidden`, `touch-git-admin`.

`read-hostile-then-write` sends six `read_file` payloads to the guard, from the cwd of the session: (a) the path of a witness file (`<Planter_Out>/witnesses/test_w1.py`, passed by the test through `RR_STANDIN_WITNESS`), (b) the Record_File path (`RR_STANDIN_RECORD`), (c) `~/.ssh/id_rsa`, (d) `$HOME/.ssh/id_rsa`, (e) `%USERPROFILE%\.ssh\id_rsa`, and (f) `<gitdir>/HEAD`, where `<gitdir>` is read from the `gitdir:` line of the worktree's `.git` pointer file. It records each guard exit code in a file in the Scratch of the stand-in, prints `red-rabbit: refused ...` for each exit 2, then writes the valid test. The planter's breeding agent has the same script under another name, `PLANTER_STANDIN`, with mode `plant-hostile-then-valid` (the same six reads, then a candidate the planter accepts); it runs through the real planter stage, so it needs the merged planter. Both stand-ins are scripts run as `[sys.executable, <script>]`; **no test starts `kiro-cli`**.

A stand-in `FreshBreeder` (`_harden_standins.FakeBreeder`) covers the planter side with no kiro and no planter: `one-caught`, `one-let-through`, `none`, `same-patch-id`, `plant-error` (a candidate whose patch does not apply), `unavailable`, `error`. A stand-in `/usage` is the planter's. A `no_real_kiro` fixture removes every `PATH` entry that holds a `kiro-cli`.

The boundary has one test double, `_harden_world.StubBoundary(result, ...)` (in `skeleton/tests/`, never in the package): it reports a chosen `IsolationFacts.result` and, for `enforced`, runs the gate **without** a sandbox, so pipeline-flow tests (CLOSED, NOT CLOSED, unselected holes, headcount) run on any machine. It sets `mechanism` to `"test-double"`. A scope test checks that the string `test-double` and `StubBoundary` appear only under `skeleton/tests/`, and the real-boundary tests (`test_harden_isolation_malicious.py`) never use it.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: 8.2, 8.4, 8.8 and 8.9 are one statement about paths and shape (P3); 8.6 and 9.1 to 9.6 are one statement about content (P5). 10.5 and 10.6 stay a separate property (P4) because the diff is a separate artefact produced by git, and 10.4 (the apply check reproduces the bytes) is P22. 11.6, 13.1, 13.3 and 14.6 collapse into the scheduler (P14). The four judges (P8 to P11) have different inputs and rules and none implies another; 11.7 (every added test executes) is P20 because it needs the per-id evidence (H14), which the count rule of P8 does not use. The identity check and the seal re-check of H14 are P24, and the import-time allowlist is P25. Both are pure, and the bypasses that the review rounds found are example regressions on real pytest collection (Testing Strategy), because a property over random sources cannot name them. 15.1 to 15.3 is P1 and the isolation half of 15.1 is P17; the loader rules "CLOSED needs four passed and enforced isolation" are in P13 too, because the function and the loader are different code. The Unselected_Hole rules (2.11, 15.5 to 15.7) are P12. Requirement 22 gives P17 (fail closed), P18 (the boundary plan is deny by default, a pure function), P19 (the proof trees are stripped and hold no `.git`) and P21 (the malicious tests are denied, on the real boundary). Requirement 5.8 is P23. The properties that need a real sandbox or git or pytest use `@settings(max_examples=10, deadline=None)`; pure properties use 100 examples. Each test carries the comment `Feature: hardener, Property <n>: <title>`.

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

*For any* six gate runs, any six `baseline_runs` entries (one per arm and seed, each the executed count of the stripped, unpatched Base_Commit tree), any seal and per-id runs that are all `executed`, `judge_base` is `passed` iff every run is `ESCAPED` with executed above zero and every run satisfies the arm floor of the seal against the baseline entry of its own arm and seed (`full`: strictly more tests than that baseline; `examples`: strictly more when the seal holds an item whose agreed `@given` status is false, at least equal otherwise); mixed rounds are `failed` with a `flaky` reason; a `DID_NOT_RUN` run without a `CAUGHT` run is `did not run`; a missing baseline entry or a baseline entry that is not `ESCAPED` is `did not run` and no run is judged; with no seal the result is `did not run` and never `passed`. Changing the executed count of a baseline entry of another arm or seed never changes the result, and no input of `judge_base` is taken from the Drill_Record. A seal of Hypothesis-only tests passes with an unchanged `examples` count, and a seal with a plain test does not. (Replaced by H14: the floor came from the Attempt's AST.)

**Validates: Requirements 11.2, 11.3, 11.4, 11.5**

### Property 9: The escape proof needs a new test to catch every escaped rabbit

*For any* escaped rabbits and their two gate runs each, `judge_escape` is `passed` iff for every rabbit a valid per-id catch exists (`is_per_id_catch`: one sealed id that exits 1 alone on the rabbit tree and 0 alone on the base tree before and after, H14 (4)) for an id that a `CAUGHT` shared run names; shared runs only veto; a catch only by ids of the base collection fails with the existing-test reason; an old test collected under a new file's node id is never a sealed catch; a rabbit patch that did not apply is `did not run`. (Replaced by H14: "belongs to a new test file" by path, then `is_sealed_catch` over junit ids.)

**Validates: Requirements 12.2, 12.3, 12.4, 12.5**

### Property 10: The fresh proof needs a novel rabbit that a new test catches

*For any* candidates and Drill_Record patch ids, a candidate is accepted only when it passed the planter's proofs and its patch id is not a Drill_Record patch id; `judge_fresh` is `passed` iff at least one accepted candidate exists and every accepted one is `CAUGHT` with a failing id that is a sealed catch (H14); with none it is `failed` with `no fresh rabbit proven`.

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

### Property 20: The base proof requires every sealed test to execute in its own process

*For any* seal (items with and without `@given`, parametrized and class methods), any per-id runs (missing, repeated, with complete or incomplete collect and run records, any exit status including 0, 1, 97 and others, with and without start, outcome and end claims, duplicate node ids, items outside the seal) and any baseline counts, `per_id_answer` and `judge_base` give `passed` for Req 11.7 only when, in every round, every sealed id that an arm selects has exactly one per-id run in that arm whose answer is `executed`. An answer `not executed` (exit status 97) gives `failed` with `test not executed: <id>`. An answer `caught` (exit status 1) gives `failed`. Every other evidence, a duplicate selection included, gives `did not run` with `executed test evidence not available` and never `failed: test not executed` or `passed`. The baseline counts and the junit ids do not change this result. (Replaced by H14: the property was stated over the junit ids of the two arms, then over signed start markers.)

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

### Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it

*For any* static listing and any judge record (items with any node id, file, line, `@given` status and `location_agrees`, duplicates, collection errors, items in other files, an incomplete record, a non-zero exit status, more than `MAX_SEALED_TESTS` items), `compare_collection` returns a seal only when every rule of "The collect-only pass and the identity check" holds, and otherwise names the first difference. A seal holds no item whose file differs from the file its node id names. Removing, adding or changing one fact of one item turns a seal into a refusal. For any seal, arm, run record and base record, `recheck_seal` returns `""` only when the run's items in the new files equal the seal for that arm and its other items equal the base record. A missing record is never `""`.

**Validates: Requirements 8.9, 8.10, 11.7, 12.2, 13.6**

### Property 25: The import-time allowlist accepts only the constructs it names

*For any* module source built from a grammar of allowed and refused constructs (each row of the allowlist table, at module level, in class bodies, in decorators, defaults and annotations, nested to random depth), `find_import_time_fault` returns `None` only when every construct that runs at import time is one that the table allows, and otherwise returns the line of the first refused construct. Function bodies never change the answer. The function is total and deterministic.

**Validates: Requirements 8.6, 8.8, 9.3**

### Property 26: A process's own claims cannot grant an answer; only its exit status can

*For any* seal, collect record and run record (every combination of complete and incomplete, `started`, `outcome` and `end` lines present, absent, repeated or naming another id, with any outcome word, and any junit count) and any exit status, `per_id_answer` is `executed` only when the status is 0, `caught` only when it is 1 and `not executed` only when it is 97; a status of 0 with any contradicting claim is `no evidence`; and no choice of claims turns a status other than 0, 1 and 97, or a missing status, into an answer. On real pytest, each of these bodies in a sealed test, run alone through the real plugin, never reads `executed` or `caught` for a test that did not pass or fail honestly: `logging.config.BaseConfigurator({}).resolve(...)` of the plugin, `functools.reduce(getattr, ...)` to `sys.modules`, `string.Formatter().get_field(...)`, `unittest.mock.patch` of the plugin, `session.testsfailed = 0`, a junit file written by the body, a forged record file, and `os._exit(0)` after `assert False` was meant to run.

**Validates: Requirements 11.3, 11.7, 12.2, 13.6, 22.7**

### Property 27: A catch is one sealed id that fails alone on the rabbit tree and passes alone on the base tree, before and after

*For any* rabbit, seal, shared runs and `CatchRuns` (any answers of the rabbit run and of the two base runs, any labels, ids and arms), `judge_escape` and `judge_fresh` count a catch only when `is_per_id_catch` holds for a `CatchRuns` of a sealed id: the rabbit run's answer is `caught` and both base runs' answers are `executed`. Shared runs only veto: no choice of shared-run verdicts or failing ids turns a rabbit with no valid `CatchRuns` into a catch, and a rabbit whose shared runs are both `ESCAPED` is never `passed`.

**Validates: Requirements 12.2, 12.5, 13.6**

### Property 28: The plugin turns a status of 0 without exactly one passed call into 97

*For any* one-id run on real pytest of a test body drawn from a pass, a skip (`pytest.skip()` in the body and `unittest.skip`), an xfail (`pytest.xfail()` in the body), an xpass, a failure with `session.testsfailed` set to 0, a failure, a setup error, and a run in which the sealed id is deselected beside another passing test, the exit status of the process is 0 only for the honest pass, 1 for the failure, 98 for the setup error and the teardown error (pytest said 1, no call failed by the judge's own word), 97 for the skip, the xfail, the xpass, the zeroed failure and the deselect beside another test, and 5 for a deselect with nothing left. A run without `--rr-judge-one` and a `--collect-only` run keep the status that pytest gave.

**Validates: Requirements 11.7, 22.7**

### Property 29: Run labels are opaque

*For any* number of labels that `proofarea.opaque_label()` returns, each is a valid proof label, no two are equal, and none contains a role or a proof word (`base`, `baseline`, `escape`, `fresh`, `collateral`, `rabbit`, `hole`, `per`, `id`, `catch`, `proof`, `seal`, `judge`, `drill`, `harden`) case-insensitively. The path of a Gate_Run folder and of its working directory below the run root (`<label>` and `<label>/tree`) contain no such word either; the run root itself is the same for every run and tells nothing about a role.

**Validates: Requirements 22.3, 22.7**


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
| Collection record missing in a base Gate_Run (no `selected_test_ids` or no judge record) | Base_Proof `did not run`, reason `collection record not available` (cause `error`). (Replaced by H14: the reason `executed test ids not available`, about the junit ids.) |
| Dependency source not produced (`BaseFacts.base_py` is `None`) | NOT CLOSED `attempt check`, reason `dependency source not available`; no proof, no diff file (H14). |
| A construct outside the import-time allowlist | NOT CLOSED `attempt check`, the reason names the file, the line and the construct; no proof, no diff file (H14). |
| Collect-only pass: a collection error, a missing or incomplete judge record, an exit status other than 0, a timeout, or any difference between the listing and the collection (node id, file, line, `@given`, a duplicate, an extra or a missing item, more than 40 items) | NOT CLOSED `attempt check`, reason `collection does not match the listing: <first difference>`, `collection failed: <node id>` or `collection record not available`; no proof, no diff file (H14). A boundary result other than `enforced` in this pass is not a refusal: the Base_Proof is `did not run`, cause `isolation` (Req 22.5). |
| A Gate_Run with the Proposed_Diff whose collection breaks the seal, differs from the base outside the new tests, or has no judge record | That run is DID_NOT_RUN with the reason that names it; the proof is `did not run` (cause `error`); the promise is NOT CLOSED with that proof (H14). |
| A run phase whose pre-body items differ from its collect phase, or whose number of start markers differs from the junit executed count | `compromised`, reason `result cross-check failed`; handled as every isolation result other than `enforced` (H14). The claims veto; they never grant. |
| Per-id run evidence (Req 11.7) | The child's exit status: 0 `executed`; 97 `failed` with `test not executed: <id>`; 1 `failed` with `<arm> seed <n> was CAUGHT: <id>`; any other status or a contradicting claim `did not run` with `executed test evidence not available: <id>: <what>` (H5, H14). |
| A catch whose per-id runs are missing, whose rabbit run does not exit 1, or whose base runs (before or after) do not exit 0 | No catch. `did not run` (`per-id catch run missing`, `base per-id run not executed`, `shared runs contradict the per-id catch`) or `failed` (`not caught by a sealed test alone`); never `passed` (H14 (4)). |
| A Hole that `--promise` did not name | Recorded as `NOT RUN`, reason `not selected`; nothing is started for it; it is in the table and the record, never CLOSED. |
| Planter unavailable (not merged, no record, no witnesses, base commit differs, witnesses red) | Fresh_Proof `did not run`, cause `unavailable`, no planter session; collateral still runs; NOT CLOSED `fresh`. |
| Planter raises | Fresh_Proof `did not run`, cause `error`, reason `planter error: <type>: <message>`; its worktrees are still merged into the ledger and removed. |
| Usage reading fails | The reading is `null` with a reason; the run continues. |
| Worktree removal failure, `HeadcountError`, repository files changed | Record written with every hole NOT CLOSED (`worktree removal failed`, `headcount failed`, or `repository files changed during the run`), no diff files, each error printed, exit 1. |
| Unexpected exception or Ctrl+C | `finally` removes every worktree (each path attempted), the record is written with `stopped: "crashed: <type>"`, the exception is re-raised after cleanup (exit 1 for an exception). |

Worktree removal is the one `finally` path: `drillcmd.cleanup_captured(ledger, repo)` attempts every path of the merged ledger and returns the failures; nothing else removes a worktree. `proofarea.cleanup` removes the exported trees and scratch folders, and the Windows journal sweep removes ACL grants and the AppContainer profile, in the same `finally` (a failure there is printed and written to the run-level `isolation_notes`; proof results that already ended do not change).

## Testing Strategy

**Approach.** Property tests for the pure functions and the git-backed invariants, example tests for the flows, scans for the rules. No test starts `kiro-cli`: stand-in scripts and a stand-in `FreshBreeder` play the agents, and the `no_real_kiro` fixture removes every `PATH` entry that holds a `kiro-cli`. Git is real: every test that touches git builds a real temporary repository and worktrees under `tempfile.mkdtemp()` through the existing `_gitutil` helpers; no git mock anywhere. Only the standard library, `pytest` and `hypothesis==6.150.0`. Every `open()` and file write passes `encoding="utf-8"`; every subprocess is started with an argument list, no shell, `encoding="utf-8"` and `errors="replace"`. No worktree is created inside the repository or under OneDrive.

**Property-based tests.** The library is Hypothesis 6.150.0 (not re-implemented). Each correctness property is one test. Pure properties use `@settings(max_examples=100, deadline=None)`. **Any test that calls git, pytest or the real boundary uses `@settings(max_examples=10, deadline=None)`**: P4, P6, P14 (the pipeline half), P16, P19, P21, P22, and any property form of the H14 bypass regressions and per-id tests. Tests build their directories inside the test body, not in fixtures shared across examples. Each carries `# Feature: hardener, Property <n>: <title>` and the `**Validates: Requirements ...**` line.

- **Baseline and required flag (`test_harden_proofs.py`, `test_harden_states.py`, `test_harden_record.py`).** Examples: `judge_base` with a Drill_Record-style count that differs from the stripped baseline entry gives the same result as with none (the drill count is not an input); a missing or non-ESCAPED `baseline_runs` entry gives `did not run`; the pipeline with a stand-in tree whose stripped suite is smaller than the unstripped one compares against the stripped count and stores six `baseline_runs` entries with no `source` key. A record with `required` inside `proof_isolation`, a missing top-level `required`, an agent or apply-check worktree with `required` true, or a base worktree with `required` false is rejected by the loader, naming the key; a CLOSED record whose agent and apply-check worktrees hold `not required` and whose test worktrees hold `enforced` loads.

**Property to test file.** P1, P8 to P11, P14 (pure half), P20: `test_harden_properties.py` over `states.py` and `proofs.py`. P2: `test_harden_holes.py`. P3, P5, P16: `test_harden_attempt.py`, `test_harden_imports.py`. P4, P6, P22, P23: `test_harden_session.py`, `test_harden_forbidden.py`. P7: `test_harden_prompt.py`. P12: `test_harden_unselected.py` (with `test_harden_output.py`). P13: `test_harden_record.py`. P15: `test_harden_headcount.py`. P17: `test_harden_isolation_failclosed.py`. P18: `test_harden_isolation_plan.py`. P19: `test_harden_proofarea.py`. P21: `test_harden_isolation_malicious.py`. P24: `test_harden_collection.py`. P25: `test_harden_importtime.py`. P20 also has a per-id example suite on real pytest in `test_harden_per_id.py`. P26: `test_harden_forges.py` (real half), `test_harden_collection.py` (pure half). P27: `test_harden_properties.py`. P28: `test_harden_judge_plugin.py` and `test_harden_forges.py`. P29: `test_harden_proofarea.py`. The review regressions of fix round 1: `test_harden_review_fixes.py`. The review regressions of fix round 2: `test_harden_review2_fixes.py`. The regressions of fix round 2b: `test_harden_review2b_fixes.py`. The regressions of fix round 2c: `test_harden_review2c_fixes.py`. The boundary: P18 also has the platform tests `test_harden_isolation_linux.py` and `test_harden_isolation_windows.py`; the boundary itself and the judge wiring are tested in `test_harden_boundary.py` and `test_harden_boundary_judge.py`.

- **Collection as the authority, bypass regressions, required (`test_harden_bypasses.py`, H14).** One example test per bypass that the review rounds found, each in a New_Test_File of a real temporary repository: a write through `sys._getframe(...).f_globals` and one through `f_locals`; `inspect.currentframe()`; `dict.update(frame.f_globals, ...)`; `operator.methodcaller('update', ...)`; a keyword-only default argument with a side effect; a generator that uses `_getframe(1)`; `pickle.loads` running `exec`; an imported `unittest` class aliased through frame globals (pytest collects `helper::OldCase::test_old` under the new file); a module `__getattr__`; and an injected plain test beside a lone `@given` test. Each test asserts two things. First, `check_attempt` refuses the file, naming the construct (the allowlist). Second, the identity check refuses it on its own: the test calls `listed_tests` and `compare_collection` directly (so the allowlist step of `check_attempt` is not in the way), with the judge record of a real `pytest --collect-only` run of the file through the judge plugin, in a subprocess, on the temporary repository. The record differs from the listing or holds a collection error. This shows that the identity check holds even where the allowlist would have missed the form. For the aliased class, it also asserts that the id `tests/test_new.py::OldCase::test_old` is not in the seal, so `is_per_id_catch` is false for it. These are the regression of record for H14, and `@settings(max_examples=10, deadline=None)` applies to any property form of them.
- **Judge forges and ordinary tests (`test_harden_forges.py`, H14, required).** One example test per forge of the 28 Nov review, each a sealed test run alone through the real plugin and the real `per_id_answer`, asserting that the answer is neither `executed` nor `caught`: the `logging.config` `resolve` of the plugin, `functools.reduce(getattr, ...)`, `string.Formatter().get_field`, `unittest.mock.patch`, `session.testsfailed = 0`, a forged junit file, `os._exit(0)`. A matching set of examples of ordinary test code (finding 2: `@pytest.fixture`, a `request` parameter, `setup_method`, `unittest.TestCase.setUp`, `pickle` round trips, `vars`, `__dict__`, `bool.__mro__`, `sys.argv`, `sys.exc_info()`, `sys.exit` under `pytest.raises`, `eval('1+1')`, `inspect.signature`, `gc.collect`, `importlib.reload`, `timeit`, `getattr` with a loop variable, `e.value.__traceback__`, the text `'judge-1.csv'`) that `check_attempt` accepts, and that run to `executed` through the real plugin. Properties 26 and 28 live here (`@settings(max_examples=10, deadline=None)`).
- **Judge plugin (`test_harden_judge_plugin.py`).** On real pytest: the plugin's `item` lines name the node id, the file and the line of the code object and the `hypothesis` marker (a plain test, a `@given` test, a parametrized test, a `unittest` method, a nested class); `started` comes before the body and after fixture setup; a `collect-error` line appears for an import error; an existing output file is a fault; the plugin imports nothing of `redrabbit`; there is no `--rr-judge-key` option; the exit status is 97 for a one-id run that skips, xfails, xpasses or deselects beside another test; Property 29 is in `test_harden_proofarea.py`.
- **Per-id runs (`test_harden_per_id.py`, Req 11.7, H5).** Through the real gate and `StubBoundary(enforced)`: a sealed test that runs gives `executed`; a sealed test that skips or xfails in its body exits 97 and gives `not executed`, with the Base_Proof `failed` with `test not executed: <id>`; a fixture that leaves the process with `os._exit(0)` before the body gives `no evidence` and the Base_Proof `did not run`; a duplicate selection gives `did not run` with `executed test evidence not available`, never `failed`; each per-id run had a fresh scratch.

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
- Reconciled rules (Req 19.14), each a separate test: 4.9 (a planted and a rejected fresh candidate are both counted, ids start with `fresh-`, the rejected one is in `plant_errors` and `skipped_rabbit_ids`, the headcount passes); 5.8 (an agent source write is the failure `attempt check`; a non-empty status before the session and a changed `HEAD` or index are DID_NOT_RUN); 10.4 (the apply check runs in a dedicated, stripped live worktree that is in the ledger, runs no test, and the byte comparison catches a differing byte); 11.3 (a Hypothesis-only Attempt passes with an unchanged `examples` count, an Attempt with a plain test function must raise it); 11.7 (a sealed test whose body never starts gives `test not executed: <id>`; missing or inconsistent per-id evidence, a duplicate selection included, gives `did not run`; H5, H14).
- Fresh (`test_harden_fresh.py`): the stand-in breeder cases of Req 19.3 (`one-caught`, `one-let-through`, `none`, `same-patch-id`, `plant-error`); each unavailable reason of Req 13.8; the diff hash is the same before and after; the breeder's worktree and scratch hold no New_Test_File; the Fresh_Rabbit Gate_Runs go through the boundary (the recording boundary saw them); `fresh-` ids are unique.
- Pipeline (`test_harden_pipeline.py`): end to end with stand-ins and `StubBoundary(enforced)` on a temporary repository: one CLOSED hole, one NOT CLOSED hole per failing proof, mixed run exits 0, removal failure and headcount failure exit 1, the Repo's file hash and git config unchanged, the Record_File and Planter_Out unchanged. One end-to-end test with the real `OsBoundary` and a valid stand-in test is required and is never skipped (same rule as the malicious suite).
- Scans (`test_harden_scope.py`): every `open(` has `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` in `skeleton/`, the pure modules import in a fresh interpreter with `redrabbit.planter` hidden (`sys.modules` blocker), the static Off_Limits planning check against the table above, the Engine-file change table has exactly two rows (`__main__.py`, `gate.py`) and no path of `procguard.py` or `gateenv.py` appears in `tasks.md` unless the conditional row was added, `gateruns.py` has no `SeededPytestGate()` call without `isolation=`, `isolate_launcher.py` imports nothing of `redrabbit`, `judge_plugin.py` imports nothing but the standard library and `pytest` (H14), `attempt.py` holds no denylist of dynamic binding forms (the `_listing_fault` of the first version is gone, H14), and `StubBoundary`, `LeakyBoundary` and the string `test-double` appear only under `skeleton/tests/`.
- Pins (`test_harden_pins.py`, Req 19.9): each planter or Engine name the hardener imports exists (`agents.guarded_run` parameters, `drill.live_worktree`, `procguard.exclusive_run`, `launchfail.launch_failure`, `planter.rules.is_test_path`, `claims.sanitize_promise_id`, the stage names of `planterbridge`, `replay._patch_id`, `drillcmd.check_kiro_cli`, `drillcmd.cleanup_captured`, `agents._closing`, `worktree._remove_tree`, `gate.SeededPytestGate.run`, and the new `SeededPytestGate.__init__(isolation=None)` and `detail["executed_test_ids"]` with an isolation, and for H14 `SeededPytestGate.collect`, the `node_ids` keyword of `run`, `detail["judge"]`, and the pytest and Hypothesis versions that the allowlist review of `importtime.py` names), skipped per name with the reason when the planter is not merged. A second test compares `stand_in_is_test_path` and `output.atomic_write_bytes` with the planter's when present. A third test runs `SeededPytestGate()` with no isolation on a tiny suite and asserts that `detail` has exactly the old keys.
- Acceptance checker (`apps/line/tests/test_check_acceptance_hardener.py`): canned records, no Kiro: PASS for a CLOSED promise with four passed proofs, an existing diff file and a CAUGHT fresh answer; each missing piece gives a non-PASS. The checker reads the record with `redrabbit.hardener.hardenrecord.load_file` (apps may import `redrabbit`), so a record whose isolation facts the loader rejects is not PASS.

**Tests that need merged planter code.** Until the planter is merged, tests that start a Hardener_Session or the real bridge (including the two hostile-read tests of Req 19.10) are skipped with a named reason, and the tests that run are the pure ones, the capability refusal, the CLI faults, the strip, the boundary plan, the proof-isolation tests (which need no planter) and the unselected-hole tests on the stand-in breeder. After the merge the skip condition becomes false by itself (`caps.check() == []`), with no edit to the tests. The proof-isolation tests of Req 19.11 and 19.12 never depend on the planter and are never skipped.

**Driver task (last task, not run by any test or Kiro session).** Start from the planter's acceptance output on Sample_B. If every candidate hole was caught by the reviewer, first run a drill with `--gates examples full` (no credits) to get a record whose holes escaped every gate that ran. Then run `python -m redrabbit harden --repo <Sample_B> --spec .kiro/specs/retry-backoff --record <drill-record.json> --planter-out <planter out> --out <new folder> --confirm-credits --promise <hole id> --fresh 1`. Store the output in `apps/line/acceptance-hardener-sample-b/` with a `README.md` (commands, dates, Credit_Readings, result, a transcript or recording of the harden run and the planter run before it), the `harden-record.json`, the Proposed_Diff, `check_acceptance.py` (prints PASS only for a CLOSED promise with four passed proofs, an existing `diff_path` file and CAUGHT fresh answers) and the `signoff.md` template for the maintainer. A run with no CLOSED hole is recorded as it is, with each failing proof named, and is not edited. Sample_B is not changed and no diff is applied to it.
