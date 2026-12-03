# Requirements Document

## Introduction

This spec lets Kiro close the holes that a drill found. After a drill, a promise whose rabbits escaped every gate that ran is a hole: the project's gates would have let a bug against that promise reach review. The new command, `python -m redrabbit harden`, starts a Kiro agent, the hardener, for each hole. The hardener may write new test files and nothing else, and it never sees the witness, the rabbit's diff, the rabbit's bug shape or the planter record. It adds the missing example test or property for that promise.

Red Rabbit then proves the fix instead of trusting it. A promise is CLOSED only when four proofs hold: the project's whole suite plus the new tests passes on the unchanged base commit three times in a row; each escaped rabbit of the promise is now CAUGHT by the tests gate; a fresh rabbit for the same promise, bred by the planter after the hardener's tests were fixed and never shown to the hardener, is also CAUGHT; and no rabbit that a test gate caught before is let through now. Anything else is NOT CLOSED, with the failing proof named. Every proof that executes an agent-authored test runs it inside a fail-closed proof isolation boundary (Requirement 22), so that a hardener "test" can neither read forbidden material nor change source or output to manufacture a catch. Every Hole of the input record appears exactly once in the `harden-record.json`; a Hole that `--promise` did not select is recorded as NOT RUN and is never CLOSED.

The closing shot of the demo video is: "Kiro's hardener writes the missing test, a fresh rabbit is caught".

The spec builds on `skeleton-core` (parser, records, worktree manager, seeded pytest gates, headcount), `containment` (live list, hardened gate environment, `procguard`, `guarded_run`, the machine-wide turn), `gates` (the Gate protocol), `slice` (the drill command, the promise map) and `planter` (the stage functions, the test-path rule, the read-root check of the Kiro hook, the usage reading, the launch-failure classifier). It adds orchestration, three checks (the attempt check, the library check, the collateral comparison), and one record file, `harden-record.json`.

### Background

- `agents.HARDENER(tests_path)` already exists. It has the tools `read` and `write`, trusts `read_file` only, and sets exactly one allow-only `fs_write` rule on `<tests_path>/**` plus the shell deny rule. `agents.guarded_run` is the only code that starts an agent. For the agent named `red-rabbit-hardener` it first calls `_check_clean_tree`, which raises when `git status --porcelain` of the worktree lists any entry or when the tree of `HEAD` differs from the tree of the base commit. A worktree from which files were deleted therefore fails that check unless the deleted paths are hidden from `git status`.
- `agents.launch_args` puts `--v3` right after `chat`. `guarded_run` answers DID_NOT_RUN when the preflight probe fails, when the Kiro hook never fires, and when no `AGENT:` line appears.
- A probe of `kiro-cli` 3.5.0 on 22 Nov 2026 (`chat --v3 --no-interactive --agent <name> --trust-tools=read_file`) is recorded in the planter spec. It showed that one `allow` rule on a folder approves both write tools, `fs_write` (payload keys `path` and `text`) and `str_replace` (keys `path`, `oldStr`, `newStr` and `replace_all`), with only `read_file` trusted, so the agent config is the write boundary for tool calls but does not stop a write the rule allows from landing in an unwanted file name under the folder. The same probe showed that a `read_file` of a `~` path outside the worktree succeeded before a read check existed, that a guard refusal leaves `kiro-cli` exiting with code 0, and that a refused write prints `[tool] status: Failed: Write File` on stderr.
- The planter spec adds a `--read-root` check to the Kiro hook guard (`_guard.py`, `kirohook.py`), an opt-in `read_root` and `contained` argument pair on `agents.guarded_run`, an `AgentRun.launched` flag, `drill.live_worktree`, `procguard.exclusive_run`, `launchfail.launch_failure`, and the package `redrabbit.planter` (the rule `rules.is_test_path`, `rules.is_source_path`, `claims.sanitize_promise_id`, `diffcheck.check_diff`, `usage.read_usage`, `usage.credits_used`, the session runner, the proof). It is built at the same time as this spec in another lane and may not be merged when this spec is built.
- The sample B repository tracks hand-written witnesses in `.kiro/red-rabbit/witnesses/` and `.kiro/red-rabbit/v2/` next to its tests in `tests/`. A hardener worktree of the base commit would therefore hold witnesses unless they are deleted from the disk.
- The four proofs run agent-authored Python. `SeededPytestGate` starts pytest directly in the proof worktree with the privileges of the user, `procguard` only kills process trees, and `gateenv` only disables git transports. None of the three restricts what a test file reads or writes. Without a boundary a hardener "test" could read a witness, a rabbit patch or a record, or could rewrite source or output so that a rabbit appears CAUGHT. Requirement 22 closes that gap.
- `DrillRecord.answers` maps `(rabbit_id, gate, seed)` to a `GateAnswer` with the verdict `CAUGHT`, `ESCAPED` or `DID_NOT_RUN`. The pytest gates are named `examples` and `full`; the reviewer gate is named `reviewer`. `GateAnswer.failing_test_ids` and `GateAnswer.tests_executed` are read from the `detail` of a pytest gate answer.

### Scope

In scope: the `harden` subcommand; the hole selection; the hardener agent session and its worktree; the attempt check and the library check; the proposed diff; the four proofs; `harden-record.json`; the cost record; offline tests with stand-in executables; the driver's acceptance run on cachetools v7.2.3 and the separate person sign-off.

Out of scope: an `--apply` option (the user applies the proposed diff; Requirement 17.3 says why); a new state in the promise map; any change to the promise parser, the pytest gates' verdict rules, the planter or the wiring lane (a change that Requirement 22 needs for the proof isolation boundary is allowed and must be listed in the design's Engine-file change table, Requirement 18.3 and 18.6); hardening of guard rabbits; weakening or editing an existing test; any Kiro login handling.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **Hardener**: the Engine code that this spec adds. It selects holes, runs the hardener sessions and runs the proofs.
- **Harden_Command**: the `harden` subcommand of `python -m redrabbit`.
- **Repo**: the git repository named by `--repo`.
- **Spec_Folder**: the folder named by `--spec`, a path inside the Repo that holds a Kiro spec.
- **Record_File**: the file named by `--record`, a `drill-record.json` that `rendercmd.load_record` reads.
- **Drill_Record**: the `DrillRecord` that the Record_File holds.
- **Base_Commit**: the 40-character SHA in `base_commit` of the Drill_Record. All rabbits of the Drill_Record were planted on it.
- **Promise**: one acceptance criterion of the `requirements.md` of the Spec_Folder as `parser.parse_requirements` returns it: an id, the verbatim text and the source line. **Promise_Id** is its id. **Promise_Position** is its 1-based position.
- **Code_Rabbit**: a `CodeRabbit` of the Drill_Record. A guard rabbit is not a Code_Rabbit.
- **Tests_Gate**: the two pytest gates `examples` and `full` taken together. A Code_Rabbit is CAUGHT by the Tests_Gate WHEN at least one of the two answers `CAUGHT`.
- **Escaped_Rabbit**: a Code_Rabbit that has at least one answer in the Drill_Record, whose every answer has the verdict `ESCAPED`, and that has no answer with the verdict `CAUGHT` or `DID_NOT_RUN`, for every gate (`examples`, `full`, `reviewer` or any other) and every seed in the Drill_Record.
- **Hole**: a Promise that has at least one Escaped_Rabbit and is not NOT TESTED. A Promise is NOT TESTED WHEN the Drill_Record, or the key `not_tested` of the Record_File as raw JSON, names it in a `not_tested` mapping, or WHEN no Code_Rabbit of the Drill_Record has `promise_id` equal to its Promise_Id.
- **Selected_Hole**: a Hole that the run covers: every Hole, or the Holes named by `--promise`.
- **Unselected_Hole**: a Hole that `--promise` did not name. It is never hardened, never proved and never CLOSED.
- **Out_Folder**: the folder named by `--out`.
- **Harden_Record**: the file `harden-record.json` in the Out_Folder.
- **Planter_Out**: the folder that holds `planter-record.json` and `witnesses/` of the planter run that made the rabbits. It is the folder named by `--planter-out`, or the folder of the Record_File WHEN `--planter-out` is absent.
- **Witness**: a pytest file of the Planter_Out `witnesses/` folder that tests one Promise.
- **Hardener_Agent**: the Kiro agent `red-rabbit-hardener` as `agents.HARDENER(Tests_Path)` defines it, with the prompt of Requirement 7.
- **Hardener_Session**: one launch of `kiro-cli` through `agents.guarded_run` for one Selected_Hole.
- **Tests_Path**: the repository-relative folder that holds the project's tests (Requirement 8.1).
- **Hardener_Worktree**: the fresh worktree of the Base_Commit in which one Hardener_Session runs, after the strip of Requirement 6.
- **Forbidden_Material**: every witness, rabbit patch, rabbit manifest, planter file, drill output file and harden output file: the files and folders named in Requirement 6.3, the bytes of every `diff` of a Code_Rabbit of the Drill_Record, and the text of every `claim` and `situation` of a Code_Rabbit.
- **Attempt**: the set of files that the Hardener_Session left in the Hardener_Worktree, read from `git status` after the session ended.
- **Attempt_Check**: the pure check of Requirement 8 and Requirement 9 that accepts or refuses an Attempt.
- **New_Test_File**: a file that the Attempt created and that passed the Attempt_Check.
- **Proposed_Diff**: the unified diff that git computes from the New_Test_Files against the Base_Commit.
- **Gate_Run**: one run of the `examples` or the `full` arm through the Engine's seeded pytest gate, in a worktree that holds the Base_Commit, the Proposed_Diff, and optionally one rabbit patch.
- **Base_Proof**, **Escape_Proof**, **Fresh_Proof**, **Collateral_Proof**: the four proofs of Requirements 11 to 14. A proof result is `passed`, `failed` or `did not run`.
- **Fresh_Rabbit**: a rabbit that the planter breeds for a Selected_Hole after the Proposed_Diff is fixed, that passes the planter's own proofs, and whose patch id differs from the patch id of every Code_Rabbit of the Drill_Record.
- **Planter_Stage**: the Engine function of the planter spec that breeds and proves candidates for one Promise.
- **CLOSED**, **NOT CLOSED**: the two final states of a Selected_Hole (Requirement 15). **NOT RUN**: the only state of an Unselected_Hole.
- **Proof_Worktree**: a worktree of the Base_Commit in which a Gate_Run executes a New_Test_File or in which the Proposed_Diff is checked: the worktrees of the Base_Proof, the Escape_Proof, the Fresh_Proof, the Collateral_Proof and the apply check of Requirement 10.4.
- **Proof_Scratch**: the one folder outside the Proof_Worktree, the Repo, the Out_Folder and the Planter_Out, that a Gate_Run may write to (temporary files, the pytest cache and bytecode).
- **One_Id_Run**: a Gate_Run that selects exactly one sealed test id and runs it as its own child pytest process, started and waited for by the Hardener's gate (the supervisor). The answer of a One_Id_Run is the child's operating-system exit status together with the plugin's body-free collection record of that run: 0 is `executed`, 1 is `caught`, 97 is `not executed`, any other status is `no evidence`. What the child writes about itself (start markers, outcome lines, the junit file, the summary line) is a claim that can remove an answer and never grants one.
- **Proof_Isolation**: the operating-system-enforced boundary of Requirement 22 inside which every Gate_Run that executes a New_Test_File runs. It denies the read of Forbidden_Material and the write of every path except the Proof_Scratch.
- **Sentinel**: a harmless file that a test creates in a temporary folder to stand for forbidden material or for a path that must not be written. It holds fixed text that is not a secret.
- **Kiro_Session**: one launch of `kiro-cli` through `agents.guarded_run`, whether for the Hardener_Agent or for the planter's breeding agent.
- **Read_Root**: the root of a worktree, outside which the Kiro hook refuses every `read_file` call.
- **Turn**: the machine-wide run lock that `procguard.run_contained` holds while a contained command runs.
- **Credit_Reading**: the text that the `/usage` command of `kiro-cli` shows, with the named credit figures parsed from it when they can be parsed.
- **Headcount_Record**: the `DrillRecord` that the Hardener builds in memory to feed `run_headcount`.
- **Stand_In**: a small Python script that plays `kiro-cli` in tests. No test starts the real `kiro-cli`.
- **Driver**: the person who runs the tasks that start `kiro-cli`. **the maintainer**: the person who signs off the new test (Requirement 21).
- **Sample_B**: the red-rabbit-sample-b repository (a sibling folder of this repository) with the spec folder `.kiro/specs/retry-backoff`.
- **Cachetools_Exhibit**: the open-source `cachetools` library at release v7.2.3 (commit `eba200635273fe45b67e669b84cb45f995b27c24`), the live exhibit of the acceptance run. Its planter output comes from the `plant` and `drill --gates examples full` runs on that release.
- **Off_Limits_Files**: every file that the `planter` spec or the `wiring` spec creates or changes.

## Requirements

### Requirement 1: The harden subcommand

**User Story:** As a developer, I want one command that turns the holes of a drill into proven tests, so that I do not write the missing tests by hand.

#### Acceptance Criteria

1. THE Harden_Command SHALL accept `--repo`, `--spec`, `--record` and `--out` as required arguments.
2. THE Harden_Command SHALL accept `--confirm-credits` as a flag, `--promise` as an optional repeatable Promise_Id, `--fresh` as an optional integer, `--planter-out` as an optional folder and `--kiro-cli` as an optional command prefix of one or more arguments.
3. WHERE `--fresh` is absent, THE Harden_Command SHALL use the value 1.
4. WHERE `--kiro-cli` is absent, THE Harden_Command SHALL use the command prefix `["kiro-cli"]`, and WHERE it is present, THE Harden_Command SHALL read it as the Drill_Command reads it.
5. THE Harden_Command SHALL be registered in the argument parser of `python -m redrabbit`, so that `python -m redrabbit --help` lists `harden` next to `replay`, `drill` and `render`.
6. IF `--fresh` is not an integer from 1 to 5, THEN THE Harden_Command SHALL exit with code 2 and print a message that names the value.
7. IF `--kiro-cli` is present with no argument or with an empty argument, THEN THE Harden_Command SHALL exit with code 2 and print a message that names `--kiro-cli`.
8. IF the Record_File is missing, is not valid JSON, or is rejected by `rendercmd.load_record`, THEN THE Harden_Command SHALL exit with code 2 and print the Record_File path and the loader's message.
9. IF the Base_Commit is not a commit of the Repo, THEN THE Harden_Command SHALL exit with code 2 and print the Base_Commit and the Repo.
10. THE Harden_Command SHALL resolve the Repo, read the `requirements.md` of the Spec_Folder from the Base_Commit with `git show`, and parse it, with the same Engine functions and the same exit code 2 messages as the Drill_Command (a Repo that is not a git working tree, a missing `requirements.md`, no Promise, a repeated Promise_Id, a Spec_Folder outside the Repo).
11. IF the spec hash that the Drill_Command's own function computes for that `requirements.md` differs from `spec_hash` of the Drill_Record, THEN THE Harden_Command SHALL exit with code 2 and print both hashes.
12. IF `--promise` names the same Promise_Id twice, THEN THE Harden_Command SHALL exit with code 2 and print a message that names the value.
13. IF `--promise` names a Promise_Id that is not a Hole, THEN THE Harden_Command SHALL exit with code 2 and print a message that names the value, the reason that the Promise is not a Hole (`no rabbit`, `NOT TESTED`, `caught by <gate>`, `a gate did not run`, or `not in the spec`), and the Promise_Ids of the Holes.
14. WHERE `--promise` is absent, THE Harden_Command SHALL select every Hole, and WHERE it is present, THE Harden_Command SHALL select only the named Holes.
15. THE Harden_Command SHALL check its inputs in the order: arguments, Record_File, Base_Commit, spec, `--promise`, the Out_Folder checks of Requirement 3.5 and 3.6, the Tests_Path of Requirement 8.1, the credits gate of Requirement 3.1, the capability check of Requirement 4.1, then the containment check of Requirement 4.2.

### Requirement 2: Hole selection

**User Story:** As a team lead, I want only real holes to be hardened, so that no credits are spent on a promise that a gate already catches or that was never tested.

#### Acceptance Criteria

1. THE Hardener SHALL compute the Holes from the Drill_Record and the raw JSON of the Record_File alone, with no git call, no file read beyond the Record_File and no gate run.
2. THE Hardener SHALL treat a Code_Rabbit as an Escaped_Rabbit only WHEN every answer that the Drill_Record holds for it has the verdict `ESCAPED` and at least one such answer exists.
3. IF a Code_Rabbit has an answer with the verdict `DID_NOT_RUN` for any gate, THEN THE Hardener SHALL not treat that Code_Rabbit as an Escaped_Rabbit, and SHALL record its rabbit id under the Promise with the note `a gate did not run`.
4. IF a Code_Rabbit has an answer with the verdict `CAUGHT` for any gate, THEN THE Hardener SHALL not treat that Code_Rabbit as an Escaped_Rabbit.
5. THE Hardener SHALL ignore every guard rabbit of the Drill_Record when it computes Holes.
6. WHEN a Promise is named in the `not_tested` mapping of the Record_File, THE Hardener SHALL not select that Promise as a Hole, even WHEN a Code_Rabbit of that Promise has only `ESCAPED` answers.
7. WHEN the Drill_Record holds a Code_Rabbit whose `promise_id` is not the id of a Promise of the Spec_Folder, THE Hardener SHALL not select that Promise_Id as a Hole.
8. FOR ALL Drill_Records, THE Hardener SHALL select the same Holes in the same order (Promise_Position order) on every call, and SHALL list the Escaped_Rabbits of each Hole in the order of `rabbits` in the Drill_Record.
9. FOR ALL Drill_Records, no Promise that has a Code_Rabbit with a `CAUGHT` answer and no other Code_Rabbit that is an Escaped_Rabbit SHALL be a Hole, and no Promise that has no Escaped_Rabbit SHALL be a Hole.
10. WHEN the selection holds no Hole, THE Harden_Command SHALL print the line `no holes: nothing to harden`, write a Harden_Record with an empty `promises` list, start no Kiro_Session, no pytest and no worktree, and exit with code 0 without needing `--confirm-credits`.
11. THE Hardener SHALL compute the Unselected_Holes as every Hole that is not a Selected_Hole, in Promise_Position order, so that every Hole is either a Selected_Hole or an Unselected_Hole and none is both. WHERE `--promise` is absent, THE Hardener SHALL compute no Unselected_Hole.

### Requirement 3: The credits gate and the plan

**User Story:** As a team lead, I want the command to refuse to spend credits until I confirm, so that a mistyped command costs nothing.

#### Acceptance Criteria

1. IF every input check up to the Tests_Path of Requirement 1.15 has passed, at least one Hole is selected, and `--confirm-credits` is absent, THEN THE Harden_Command SHALL print the plan, print the line `harden starts kiro-cli and costs credits. Nothing was started. Run it again with --confirm-credits to confirm.`, and exit with code 2.
2. THE plan SHALL name the Repo, the first 12 characters of the Base_Commit, the Spec_Folder, the Record_File, the Selected_Hole ids, the Tests_Path, the value of `--fresh`, the Planter_Out, the command prefix of `--kiro-cli`, and the estimate `at most <S> Kiro sessions`.
3. THE estimate S SHALL be 2 times the number of Selected_Holes (one Hardener_Session and one planter breeding session per Selected_Hole), and the plan SHALL also name 2 Credit_Readings as separate from the sessions.
4. IF `--confirm-credits` is absent, THEN THE Harden_Command SHALL start no `kiro-cli` and no pytest, create no worktree, register no live entry, and create nothing in or under the Out_Folder.
5. IF the Out_Folder exists and holds any entry, or exists and is not a folder, THEN THE Harden_Command SHALL exit with code 2 and print a message that names the Out_Folder and asks for a new or empty folder.
6. IF the Out_Folder, after resolving relative segments and symbolic links, is the Repo, lies inside the Repo, or is the Planter_Out or lies inside it, THEN THE Harden_Command SHALL exit with code 2 and print a message that names both paths.
7. WHEN the run completes, THE Harden_Command SHALL print the promise table (one line per Hole of the input record: for a Selected_Hole its final state, the failing proof WHEN NOT CLOSED, and the path of its Proposed_Diff; for an Unselected_Hole the state `NOT RUN` and the reason `not selected`), one line with the command `git -C <Repo> apply <path of the Proposed_Diff>` for each Selected_Hole that is CLOSED and for no other Hole, and a final line that names the Out_Folder, the number of Selected_Holes CLOSED, the number NOT CLOSED, the number of Unselected_Holes NOT RUN and the number of Kiro sessions started.

### Requirement 4: Containment, the turn and the headcount

**User Story:** As a judge, I want the hardener to run inside the existing containment, so that no rabbit can reach a real branch while the hardener tests them.

#### Acceptance Criteria

1. WHEN the credits gate has passed, THE Hardener SHALL check that the Engine holds each capability that the run needs: the `--read-root` check of the Kiro hook, the `read_root` and `contained` arguments of `agents.guarded_run`, `AgentRun.launched`, `drill.live_worktree`, `procguard.exclusive_run` and `launchfail.launch_failure`. IF one is missing, THEN THE Harden_Command SHALL exit with code 1, print the name of each missing capability and the sentence `harden cannot contain the hardener without them; merge the planter spec first`, and start no Kiro_Session, no pytest and no worktree.
2. WHEN the capability check has passed, THE Hardener SHALL call `containment.verify` for the Repo before the first worktree is created, and IF it raises a `ContainmentError`, THEN THE Harden_Command SHALL exit with code 1, print the message of the error, and start no Kiro_Session and no pytest.
3. THE Hardener SHALL record the remote snapshot with `containment.snapshot_remotes` and the repository file snapshot with `guardscratch.snapshot_sha256` before the first worktree is created.
4. THE Hardener SHALL create every worktree (Hardener_Worktrees, Gate_Run worktrees and planter worktrees) through `drill.live_worktree`, so that each worktree is on the live list before any patch is applied and until its removal is confirmed.
5. THE Hardener SHALL start every Kiro_Session through `agents.guarded_run` with `contained=True`, with the Kiro hook installed in the session worktree and `read_root` set to that worktree.
6. WHILE a Kiro_Session runs, THE Hardener SHALL hold the Turn, and THE Hardener SHALL release the Turn before the next pytest run or Kiro_Session starts.
7. THE Hardener SHALL run every pytest run through the Engine's seeded pytest gate (which uses `procguard.run_contained` and the environment of `gateenv.build_gate_env`), and SHALL run every pytest run that executes a New_Test_File inside the Proof_Isolation of Requirement 22.
8. WHEN the run ends or raises, THE Hardener SHALL attempt to remove every worktree that it created and that still exists, attempting each path even WHEN an earlier removal failed, and SHALL capture each `WorktreeRemoveError` with its path.
9. WHEN every worktree is removed or its removal has failed, THE Hardener SHALL build the Headcount_Record with one `CodeRabbit` for every Escaped_Rabbit of the Selected_Holes, for every re-run rabbit of the Collateral_Proof, and for every fresh candidate whose patch was tried in a worktree (whether the patch applied or was rejected), and SHALL give each fresh candidate a unique id with the prefix `fresh-` (for example `fresh-p1-AC-1-r1`) so that no id equals an id of the Drill_Record. THE Headcount_Record SHALL set `planted_count` to the number of those rabbits whose patch applied, SHALL list every one whose patch did not apply both in `plant_errors` and in `skipped_rabbit_ids`, and SHALL list every worktree path. THE Hardener SHALL then run `run_headcount` on it.
10. THE Hardener SHALL store the figures of the headcount (planted count, counted-back count, result and message) in the Harden_Record.
11. IF a removal failed, or `run_headcount` raises a `HeadcountError`, THEN THE Harden_Command SHALL write the Harden_Record with every Selected_Hole NOT CLOSED and the reason `headcount failed` or `worktree removal failed`, SHALL write no Proposed_Diff file, SHALL print each error and the path of the Harden_Record, and SHALL exit with code 1.
12. THE Hardener SHALL write no file into the Repo, change no git configuration and install no containment.
13. WHEN the run completed and the headcount passed, THE Harden_Command SHALL exit with code 0, whatever mix of CLOSED and NOT CLOSED the run holds.

### Requirement 5: Kiro launches

**User Story:** As a developer, I want every Kiro launch to be the same safe, headless launch, so that a failed launch is never mistaken for a model's decision.

#### Acceptance Criteria

1. THE Hardener SHALL build the arguments of every Kiro_Session with `agents.launch_args`, so that the argument list is the `--kiro-cli` prefix, then `chat`, then `--v3` immediately after `chat`, then `--no-interactive`, `--agent <name>`, `--trust-tools=read_file` and the prompt.
2. THE Hardener SHALL pass `--trust-tools=read_file` only, SHALL never pass `--trust-all-tools` or `-a`, and SHALL start every process with an argument list and no shell.
3. IF a Kiro_Session fails to launch (a non-zero exit code with no model output, an agent-not-found error, a login error, an unknown option, a failed preflight probe, or a Kiro hook that never fired), THEN THE Hardener SHALL answer DID_NOT_RUN for that session with a reason that quotes the error line (cut at 300 characters) and the exit code, and SHALL classify the failure with `launchfail.launch_failure`.
4. IF a Kiro_Session answers DID_NOT_RUN, THEN THE Hardener SHALL use none of its output, SHALL never count it as a decision of the model, and SHALL show the Selected_Hole as NOT CLOSED with the failing proof `hardener session` and the reason that quotes the error.
5. IF a Kiro_Session runs longer than 600 seconds, THEN THE Hardener SHALL stop its process tree and answer DID_NOT_RUN with the reason `timed out after 600s`.
6. THE Hardener SHALL build the Hardener_Agent as `dataclasses.replace(agents.HARDENER(Tests_Path), prompt=<prompt of Requirement 7>)`, so that the tools, the trusted tool, the single `fs_write` allow rule on `<Tests_Path>/**`, the shell deny rule and the excluded tools are the ones of `agents.HARDENER`.
7. THE Hardener SHALL write the agent config with `agents.write_config` into the Hardener_Worktree of the session.
8. THE Hardener SHALL record the output of `git status --porcelain=v1 -z --untracked-files=all` of the Hardener_Worktree and the bytes of the `HEAD` file and the index file of the git directory of that worktree immediately before each Kiro_Session and again immediately after it. IF the status output before the session is not empty, or IF the `HEAD` file or the index file of the worktree's git directory differs after the session, THEN THE Hardener SHALL answer DID_NOT_RUN for that session with a reason that names the fault (`dirty before session` or the changed git file) and SHALL use none of its output. THE Hardener SHALL pass every entry of the status output after the session to the Attempt_Check (Requirement 8.3), so that a write to a source file, a configuration file or any path outside the Tests_Path is the failure `attempt check` of Requirement 8.4 and not DID_NOT_RUN.
9. THE prompt SHALL end with the instruction to print the closing line `AGENT: red-rabbit-hardener <one-line summary>` last.
10. THE Hardener SHALL count a Kiro_Session as started WHEN `agents.guarded_run` launched the agent process (the `AgentRun.launched` flag), including a session that then timed out or answered DID_NOT_RUN, and SHALL not count a session that was refused before the launch.
11. IF a Kiro_Session ran, the Attempt holds no file, and the output holds a refusal line that starts with `red-rabbit:` or a line that reports a write tool with `status: Failed`, THEN THE Hardener SHALL answer DID_NOT_RUN for that session with a reason that quotes the matching line (cut at 300 characters), because `kiro-cli` exits with code 0 WHEN a tool is denied.
12. WHEN a Kiro_Session ran and its output holds one or more lines that start with `red-rabbit:` or report `status: Failed` for a read tool, THE Hardener SHALL store the first 5 such lines (each cut at 300 characters) and their number in the Harden_Record under `guard_refusals`, and SHALL keep the fact that the guard refused a read separate from the fact that the session wrote no test.
13. IF the contained run raises a `ContainError`, THEN THE Hardener SHALL answer DID_NOT_RUN for that session with a reason that quotes the error, and IF a process of the session tree is still alive after the session ended, THEN THE Hardener SHALL record an escape in the Harden_Record, SHALL start no further Kiro_Session, and SHALL show each Selected_Hole that was not yet processed as NOT CLOSED with the failing proof `hardener session` and the reason `run stopped: escaped process`.
14. WHEN `agents.guarded_run` raises `OSError` because the executable of the `--kiro-cli` prefix is missing, THE Hardener SHALL answer DID_NOT_RUN for that session with the error quoted and SHALL not count the session as started.

### Requirement 6: What is on the disk of the Hardener_Worktree

**User Story:** As a judge, I want the hardener to be unable to see the witness or the rabbit, so that its tests are written from the promise, the spec, the source and the existing tests alone.

#### Acceptance Criteria

1. WHEN the Hardener prepares a Hardener_Session, THE Hardener SHALL create a fresh worktree of the Base_Commit through `drill.live_worktree`, with no patch applied.
2. THE Hardener SHALL leave the Spec_Folder, every source file and every existing test file of the Base_Commit in the Hardener_Worktree, so that the Hardener_Agent can read the spec, the source and the project's existing tests.
3. WHEN the worktree exists, THE Hardener SHALL delete from the disk, before the first status snapshot of Requirement 5.8 (in the Hardener_Worktree) and before the first gate run (in every Proof_Worktree, Requirement 22.8): every path under `.kiro/red-rabbit/`; every entry under `.kiro/hooks/` that the Base_Commit holds; every path of the Base_Commit whose file name is `drill-record.json`, `planter-record.json`, `harden-record.json`, `rabbits.json`, `promise-map.txt` or `promise-map.html`, or ends in `.diff`; every folder named `witnesses`, `rejected` or `controls`; the Record_File path and the Planter_Out path WHEN either lies inside the Repo and is tracked in the Base_Commit.
4. WHEN the deletion is done, THE Hardener SHALL hide each deleted tracked path from `git status` of the Hardener_Worktree (by setting skip-worktree, with one guarded sparse `git read-tree -mu HEAD`, because the guarded git runners list no `update-index`) so that `agents.guarded_run` passes its unchanged clean-tree check, and SHALL not change `agents.py`.
5. WHEN the deletion is done, THE Hardener SHALL run the Leak_Scan: it walks the Hardener_Worktree on the disk (skipping the `.git` entry) and checks every file against the Forbidden_Material, by file name, by folder name, by the sha256 of the whole file against the sha256 of every `diff`, witness and manifest file, and by the presence of the text of any `patch`, `claim` or `situation` of a Code_Rabbit of the Drill_Record. IF the Leak_Scan finds a match, THEN THE Hardener SHALL start no Kiro_Session for that Selected_Hole and SHALL show it as NOT CLOSED with the failing proof `hardener session` and the reason `forbidden material on disk: <first path>`.
6. THE Hardener SHALL create every Hardener_Worktree outside the Repo, outside the Out_Folder and outside the Planter_Out (the worktree manager places it under the system temporary directory), so that the drill output folder, the witnesses and the rabbits are never inside it.
7. THE Hardener SHALL pass the Hardener_Worktree as `read_root` to `agents.guarded_run`, so that the Kiro hook answers a `read_file` call with exit code 2 unless the real path of its `path` field lies inside the Hardener_Worktree, and so that a `read_file` of a `~` path, of a path with `$` or `%`, of the Record_File path, of a witness path, and of a path derived from the worktree's `.git` pointer is refused. The offline tests of Requirement 19.10 for these refusals are required.
8. THE Hardener SHALL enforce the isolation of criteria 3, 5 and 7 by the content of the disk and by the guard, and SHALL NOT rely on an instruction in the prompt.
9. THE Harden_Record SHALL list, per worktree (Hardener_Worktree and Proof_Worktree), the isolation object of Requirement 16.11 with the number of deleted paths, the first 200 of them, the result of the Leak_Scan, and an `isolation_notes` text that states what the deletion does not cover (the link of the worktree's `.git` entry to the Repo, a witness-like text inside a file with an unlisted name, and example code inside docstrings of source files) and that states the probe result that on `kiro-cli` 3.5.0 (22 Nov 2026) a `read_file` of a `~` path outside the worktree succeeded before the read check existed.
10. IF the Engine does not hold the `--read-root` check (Requirement 4.1), THEN THE Hardener SHALL start no Hardener_Session, because the isolation of criterion 7 cannot be enforced.
11. THE Hardener SHALL not copy, link or write any witness, rabbit patch, rabbit manifest or planter file into a Hardener_Worktree at any point of a run, including the Scratch folder of the agent.

### Requirement 7: What the hardener is told

**User Story:** As a developer, I want the hardener to get the promise and the project, and nothing about the bug, so that its test checks the promise and not one bug.

#### Acceptance Criteria

1. THE prompt SHALL give the Promise_Id and the verbatim Promise text as a quoted block, name the Spec_Folder, name the Tests_Path, and name the name pattern of a new test file (`test_<words>.py`, Requirement 8.2).
2. THE prompt SHALL tell the Hardener_Agent that the project's existing tests do not fully check this Promise, to read the spec, the source and the existing tests, to add the missing example test or property for this Promise only, to use only the test framework and libraries that the existing tests already use, to write only new files under the Tests_Path, to leave every existing file unchanged, to write no skip, no expected failure, no sleep and no network call, and to print the closing line last.
3. THE prompt SHALL contain no witness text, no rabbit id, no patch text, no claim, no situation, no bug shape, no gate name, no verdict, no path of the Record_File, the Planter_Out or the Out_Folder, and the text of no other Promise as a test target.
4. FOR ALL Selected_Holes and ALL Drill_Records, THE prompt SHALL contain no substring of 20 or more characters that also occurs in the `patch`, the `claim` or the `situation` of any Code_Rabbit of the Drill_Record, except where that substring also occurs in the Promise text that the prompt quotes.
5. THE Harden_Record SHALL store the prompt of each session as its sha256 and its length, and SHALL store the text of the prompt once.

### Requirement 8: What the hardener may write

**User Story:** As a judge, I want every change outside new test files to make the attempt invalid, so that the hardener can never change source, specs, configuration or an existing test.

#### Acceptance Criteria

1. THE Hardener SHALL derive the Tests_Path as the top-level folder of the Base_Commit named `tests`, or WHEN none exists the one named `test`, and IF neither exists, THEN THE Harden_Command SHALL exit with code 2 and print a message that names the Repo and both folder names.
2. THE Attempt_Check SHALL accept a path as a New_Test_File path only WHEN all of these hold: the path lies under the Tests_Path with no `..` component and no symbolic link; `rules.is_test_path` of the planter returns true for it; its file name matches `test_*.py`; it does not exist in the Base_Commit; and the file is a regular file.
3. THE Attempt_Check SHALL read the Attempt from `git status --porcelain=v1 -z --untracked-files=all` of the Hardener_Worktree, ignoring the agent config and `kirohook.HOOK_FILE`, and SHALL treat every listed entry as part of the Attempt.
4. IF the Attempt holds an entry outside the Tests_Path, a modified, deleted, renamed or copied tracked file, a file named `conftest.py` or `__init__.py`, a file that is not a `.py` file, a file that is a symbolic link, or a file that fails criterion 2 in any other way, THEN THE Attempt_Check SHALL refuse the whole Attempt with a reason that names the first such path in the order of the status output, and THE Hardener SHALL show the Selected_Hole as NOT CLOSED with the failing proof `attempt check`.
5. IF the Attempt holds more than 5 files, or a file larger than 65,536 bytes, or a file that is not valid UTF-8, or a file that does not parse with `ast.parse`, or a file that holds no top-level function whose name starts with `test_` and no top-level class whose name starts with `Test`, THEN THE Attempt_Check SHALL refuse the whole Attempt with a reason that names the file and the failed check.
6. IF a file of the Attempt holds a decorator or call of `pytest.mark.skip`, `pytest.mark.skipif`, `pytest.mark.xfail`, `pytest.skip`, `pytest.xfail`, `pytest.importorskip`, `unittest.skip` or `time.sleep`, THEN THE Attempt_Check SHALL refuse the whole Attempt with a reason that names the file, the line and the construct.
7. IF the Attempt holds no file, THEN THE Hardener SHALL show the Selected_Hole as NOT CLOSED with the failing proof `attempt check` and the reason `no test written`.
8. THE Attempt_Check SHALL be a pure function of the Attempt's file list, file bytes, the Base_Commit's file list and the Tests_Path, SHALL never raise, and SHALL return the same answer for the same input.
9. FOR ALL Attempts, THE Attempt_Check SHALL accept the Attempt only WHEN every path of it is a New_Test_File path of criterion 2.
10. IF the Attempt is refused, THEN THE Hardener SHALL run no proof for that Selected_Hole, SHALL write no Proposed_Diff for it, and SHALL store in the Harden_Record the list of the Attempt's paths and the refusal reason.
11. THE Attempt_Check SHALL refuse a New_Test_File for what runs when pytest imports it (module-level statements, decorators, default values, annotations and class bodies) only by the import-time allowlist of the design, and SHALL NOT refuse a test for what its function bodies, fixtures, parameters or standard-library imports do, except by criterion 6 and Requirement 9. In particular `@pytest.fixture`, a `request` parameter, `setup_method`, `unittest.TestCase.setUp`, `sys`, `inspect`, `gc`, `importlib`, `pickle`, `timeit` and `eval` inside a test body SHALL be accepted. THE Hardener SHALL NOT count an AST rule or a text scan as the defence against a test that forges its own result (Requirement 22.7); that defence is the exit status of Requirement 11.9 and Requirement 12.8.

### Requirement 9: The library rule

**User Story:** As a developer, I want the new tests to use only the libraries my project already uses, so that applying them never adds a dependency.

#### Acceptance Criteria

1. THE Attempt_Check SHALL compute the Allowed_Imports of the project from the Base_Commit as the union of: the standard library module names of the interpreter that runs the Hardener (`sys.stdlib_module_names`); `pytest`; the top-level names of the project's own packages and modules (every folder with a `.py` file and every `.py` file at the Repo root or under a source folder that the Base_Commit holds); and every top-level module name that an `import` or `from ... import` statement of a `.py` file of the Base_Commit names.
2. WHERE no `.py` file of the Base_Commit imports `hypothesis` and no file named `requirements*.txt` or `pyproject.toml` of the Base_Commit names `hypothesis`, THE Attempt_Check SHALL not allow `hypothesis`.
3. IF a file of the Attempt imports (with `import`, `from ... import`, `__import__` or `importlib.import_module`) a top-level module name that is not in the Allowed_Imports, THEN THE Attempt_Check SHALL refuse the whole Attempt with a reason that names the file, the line and the module name.
4. IF a file of the Attempt calls `__import__` or `importlib.import_module` with an argument that is not a string literal, THEN THE Attempt_Check SHALL refuse the whole Attempt with a reason that names the file and the line.
5. THE Attempt_Check SHALL treat a relative import as an import of the project's own package.
6. FOR ALL Attempts, WHEN a file of the Attempt imports a module name that no file of the Base_Commit imports and that is neither in the standard library nor `pytest` nor a project module, THE Attempt_Check SHALL refuse the Attempt.

### Requirement 10: The proposed diff

**User Story:** As a developer, I want the proposed tests as a diff that git computed, so that I can read and apply exactly what the agent wrote.

#### Acceptance Criteria

1. WHEN the Attempt_Check accepts an Attempt, THE Hardener SHALL compute the Proposed_Diff with git from the files that the agent wrote in the Hardener_Worktree (`git add --intent-to-add` for the New_Test_Files and then `git diff` against the Base_Commit tree, or an equivalent that git computes), and SHALL never use a diff that the agent wrote.
2. THE Proposed_Diff SHALL hold one `diff --git a/<path> b/<path>` header with `new file mode 100644` for each New_Test_File, and SHALL hold no other file.
3. THE Hardener SHALL write each Proposed_Diff to `<Out_Folder>/p<Promise_Position>-<sanitized Promise_Id>/proposed-tests.diff` as bytes, with the sanitizing function `claims.sanitize_promise_id` of the planter, and the Harden_Record SHALL name the path.
4. WHEN the Proposed_Diff is computed, THE Hardener SHALL apply it through `drill.live_worktree` in a dedicated live worktree of the Base_Commit (a Proof_Worktree, stripped as Requirement 22.8 says) and SHALL compare the bytes of every applied file with the bytes of the corresponding file of the Attempt, and IF the Proposed_Diff does not apply or any byte differs, THEN THE Hardener SHALL show the Selected_Hole as NOT CLOSED with the failing proof `attempt check` and the git message or the first differing path. THE dedicated worktree SHALL be on the live list and in the headcount accounting like every other worktree, and the Hardener SHALL run no test in it.
5. FOR ALL Proposed_Diffs that the Hardener writes, every path in the diff headers SHALL satisfy the New_Test_File path rule of Requirement 8.2.
6. THE Proposed_Diff SHALL contain no witness, no rabbit patch, no planter file and no path outside the Tests_Path.
7. THE Hardener SHALL write the Proposed_Diff of a Selected_Hole to disk only WHEN the Selected_Hole is CLOSED or NOT CLOSED with a failing proof other than `attempt check` and `hardener session`, so that a refused Attempt leaves no diff file, and a user can read the diff of a NOT CLOSED hole to see why it failed.
8. THE Hardener SHALL write nothing into the Repo and SHALL not apply the Proposed_Diff to the Repo.

### Requirement 11: Proof 1, the base

**User Story:** As a developer, I want the new tests to be green on my unchanged code, three times, so that a flaky or wrong test is never accepted.

#### Acceptance Criteria

1. WHEN a Selected_Hole holds a Proposed_Diff, THE Hardener SHALL run the Base_Proof: in a fresh live worktree of the Base_Commit with the Proposed_Diff applied and no rabbit patch, run the `examples` arm and the `full` arm, three times in a row, with the fixed Hypothesis seeds 0, 1 and 2 (one seed per round, both arms per round).
2. THE Base_Proof SHALL pass only WHEN all 6 Gate_Runs answer ESCAPED (the gate's word for "the suite is green"), each with at least one executed test.
3. THE Base_Proof SHALL pass only WHEN, for the `full` arm, `tests_executed` of every Gate_Run is greater than the baseline of the same arm and seed, and, for the `examples` arm, `tests_executed` of every Gate_Run is greater than that baseline WHEN the Attempt holds at least one test function with no `@given` decorator, and is at least equal to it otherwise. The `examples` arm runs with `-m "not hypothesis"`, so a Hypothesis-only test is not executed by that arm and SHALL NOT be required to raise its count. Because a Proof_Worktree is stripped of Forbidden_Material (Requirement 22.8) and a stripped tree can collect fewer tests than the unstripped tree of the Drill_Record, THE baseline of this criterion SHALL be the executed count of the same arm and seed on the stripped, unpatched Base_Commit tree, measured by the Hardener before the Proposed_Diff is applied and recorded under `proofs.base.baseline_runs` (Requirement 16.4), and THE Hardener SHALL NOT use a baseline answer of the Drill_Record for this comparison. The check of criterion 7 is unchanged and applies in addition.
4. IF any Gate_Run of the Base_Proof answers CAUGHT or DID_NOT_RUN, THEN THE Hardener SHALL mark the Base_Proof `failed` (CAUGHT) or `did not run` (DID_NOT_RUN) with the first failing test id or the reason, SHALL run no further proof for that Selected_Hole, and SHALL show the later proofs as `did not run` with the reason `base proof failed`.
5. IF the Base_Proof fails in some rounds and passes in others, THEN THE Hardener SHALL record the Base_Proof as `failed` with the reason `flaky: <failing rounds>`.
6. THE Hardener SHALL run the Base_Proof BEFORE any planter breeding session of that Selected_Hole starts, so that no credits are spent on tests that fail on the base.
7. THE Base_Proof SHALL pass only WHEN every test function and every test method that the Attempt added executes in at least one of the two arms (a test with no `@given` in both arms, a test with `@given` in the `full` arm), and IF an added test executes in neither arm, THEN THE Hardener SHALL mark the Base_Proof `failed` with the reason `test not executed: <test id>`. The source of the executed test ids SHALL be the exit status of a One_Id_Run of each added test in each arm that selects it (Requirement 11.9), never a file or a line that the test process wrote.
8. THE Hardener SHALL run every Gate_Run of the Base_Proof inside the Proof_Isolation of Requirement 22, and IF the Proof_Isolation is denied, unavailable or compromised, THEN THE Hardener SHALL mark the Base_Proof `did not run` with the reason of Requirement 22.5.
9. THE Hardener SHALL read the answer of a One_Id_Run from the operating-system exit status of the child process: 0 is `executed`, 1 is `caught`, 97 is `not executed`, and any other status, a missing status or a timeout is `no evidence`. THE judge plugin SHALL turn a status of 0 into 97 in a One_Id_Run unless exactly one item was selected and exactly one call report exists, `passed`, with no other failed, errored, skipped, xfailed or deselected report. A claim of the child (a start marker, an outcome line, the junit file, the summary line) SHALL only remove an answer that contradicts it, and SHALL NOT grant `executed` or `caught`. The Hardener SHALL use no key, signature or message authentication code for these records.

### Requirement 12: Proof 2, the escape is caught

**User Story:** As a developer, I want the rabbit that got through to be caught now, so that the hole is shown to be closed.

#### Acceptance Criteria

1. WHEN the Base_Proof has passed, THE Hardener SHALL run the Escape_Proof for each Escaped_Rabbit of the Selected_Hole: in a fresh live worktree of the Base_Commit, apply the Proposed_Diff, then apply the rabbit's `patch` from the Drill_Record, then run the `examples` arm and the `full` arm with seed 0.
2. THE Escape_Proof SHALL pass for an Escaped_Rabbit only WHEN at least one of the two Gate_Runs answers CAUGHT and at least one sealed test id in its `failing_test_ids` is caught by a One_Id_Run, that is, that one id alone exits 1 on the rabbit tree and exits 0 on the tree without the rabbit, both before and after the rabbit runs (criterion 8).
3. THE Escape_Proof of a Selected_Hole SHALL pass only WHEN it passes for every Escaped_Rabbit of that Selected_Hole.
4. IF a rabbit patch does not apply to the worktree that holds the Proposed_Diff, THEN THE Hardener SHALL mark the Escape_Proof `did not run` with the git message and the rabbit id.
5. IF every failing test id of a CAUGHT answer belongs to a file of the Base_Commit, THEN THE Hardener SHALL mark the Escape_Proof `failed` with the reason `caught by an existing test, not by a new one`.
6. THE Hardener SHALL store, per Escaped_Rabbit, the answers of the two Gate_Runs (verdict, exit code, executed count, failing test ids and the reason).
7. THE Hardener SHALL run every Gate_Run of the Escape_Proof inside the Proof_Isolation of Requirement 22, and IF the Proof_Isolation is denied, unavailable or compromised, THEN THE Hardener SHALL mark the Escape_Proof `did not run` with the reason of Requirement 22.5, even WHEN a Gate_Run answered CAUGHT.
8. THE Hardener SHALL treat a Gate_Run that runs several tests in one process as a veto only: such a run SHALL NOT grant a catch, and an answer of such a run that contradicts a One_Id_Run (two ESCAPED runs beside a One_Id_Run that answers `caught`) SHALL make the Escape_Proof `did not run`. THE Hardener SHALL give every Gate_Run folder an opaque random label, so that the working directory and the label of a run do not name its role, and SHALL repeat the One_Id_Run on the tree without the rabbit after the rabbit's One_Id_Runs.

### Requirement 13: Proof 3, a fresh rabbit is caught

**User Story:** As a judge, I want a rabbit that the hardener never saw to be caught, so that the new test checks the promise and not one bug.

#### Acceptance Criteria

1. WHEN the Escape_Proof has passed, THE Hardener SHALL run the Planter_Stage for the Selected_Hole with `--fresh` as the number of candidates, using the stored witnesses of the Planter_Out, in a stripped worktree of the Base_Commit in which no New_Test_File is present.
2. THE Hardener SHALL never write a New_Test_File, the Proposed_Diff, the Attempt or any Hardener_Agent output into a planter worktree, into the planter prompt, or into the Scratch store of the planter, so that the planter breeds without the hardener's tests.
3. THE Hardener SHALL fix the Proposed_Diff (compute it and run the Base_Proof) before the Planter_Stage starts, and SHALL record the sha256 of the Proposed_Diff before the Planter_Stage starts and again after it ended, and IF the two differ, THEN THE Hardener SHALL mark the Fresh_Proof `failed` with the reason `proposed diff changed during breeding`.
4. THE Hardener SHALL accept a candidate as a Fresh_Rabbit only WHEN it passed every proof of the Planter_Stage (the patch applies, the own witness fails, every other valid witness passes, the base passes every valid witness) and its patch id differs from the patch id of every Code_Rabbit of the Drill_Record.
5. WHEN a Fresh_Rabbit exists, THE Hardener SHALL run, in a fresh live worktree of the Base_Commit with the Proposed_Diff applied and then the Fresh_Rabbit's patch applied, the `examples` arm and the `full` arm with seed 0.
6. THE Fresh_Proof SHALL pass only WHEN at least one Fresh_Rabbit exists, every Fresh_Rabbit is CAUGHT by the Tests_Gate, and each Fresh_Rabbit is caught by a sealed test id by the rule of Requirement 12.2 (a One_Id_Run that exits 1 on the rabbit tree, and exits 0 on the tree without it before and after) and 12.8.
7. IF the Planter_Stage yields no Fresh_Rabbit, THEN THE Hardener SHALL mark the Fresh_Proof `failed` with the reason `no fresh rabbit proven` and the planter's reason.
8. IF the Planter_Out holds no `planter-record.json` or no `witnesses/` folder, IF its `base_commit` differs from the Base_Commit, or IF the `redrabbit.planter` package is not importable, THEN THE Hardener SHALL mark the Fresh_Proof `did not run` with the reason that names the missing item (`planter not merged`, `no witnesses at <path>`, or `planter record base commit differs`), SHALL start no planter session, and SHALL show the Selected_Hole as NOT CLOSED.
9. THE Hardener SHALL store, per Fresh_Rabbit, its id, its patch id, its claimed bug shape and clause quote as the planter records them, its diff, and the answers of the two Gate_Runs.
10. THE Hardener SHALL show every Fresh_Rabbit to no Hardener_Agent at any point, and SHALL start no second Hardener_Session for a Selected_Hole after the planter has bred a Fresh_Rabbit for it.
11. THE Hardener SHALL run the Gate_Runs of criterion 5 inside the Proof_Isolation of Requirement 22, in a Proof_Worktree that is stripped as Requirement 22.8 says, and IF the Proof_Isolation is denied, unavailable or compromised, THEN THE Hardener SHALL mark the Fresh_Proof `did not run` with the reason of Requirement 22.5, even WHEN a Gate_Run answered CAUGHT.
12. THE Hardener SHALL count every fresh candidate whose patch was tried in a worktree, planted or rejected, in the Headcount_Record with a unique id with the prefix `fresh-` (Requirement 4.9), and SHALL name in the Harden_Record each candidate whose patch did not apply.

### Requirement 14: Proof 4, no collateral

**User Story:** As a developer, I want the new tests to leave every other result alone, so that hardening one promise never breaks the checking of another.

#### Acceptance Criteria

1. WHEN the Fresh_Proof has passed or did not run, THE Hardener SHALL run the Collateral_Proof: for every Code_Rabbit of the Drill_Record whose answer from the `examples` arm or the `full` arm is CAUGHT in the Drill_Record, run in a fresh live worktree of the Base_Commit with the Proposed_Diff applied and then the rabbit's `patch` applied, the same arm with the same seed as the Drill_Record's answer.
2. THE Collateral_Proof SHALL pass only WHEN every re-run answers CAUGHT.
3. IF a re-run answers ESCAPED or DID_NOT_RUN, THEN THE Hardener SHALL mark the Collateral_Proof `failed` and SHALL name the rabbit id, the arm, the old verdict and the new verdict.
4. THE Hardener SHALL record, for every re-run, the rabbit id, the arm, the seed, the old verdict and the new verdict, including re-runs whose verdict improved from ESCAPED to CAUGHT, and SHALL count an improvement as no failure.
5. THE Hardener SHALL treat the base-green requirement of Requirement 11 as the guarantee that the new tests pass on the witness-valid behaviour of every other promise, and SHALL not run any witness in the Collateral_Proof.
6. IF the Fresh_Proof `did not run` for a reason of Requirement 13.8, THEN THE Hardener SHALL still run the Collateral_Proof and record its result, and THE Selected_Hole SHALL be NOT CLOSED with the failing proof `fresh`.
7. THE Hardener SHALL run every re-run of the Collateral_Proof inside the Proof_Isolation of Requirement 22, and IF the Proof_Isolation is denied, unavailable or compromised, THEN THE Hardener SHALL mark the Collateral_Proof `did not run` with the reason of Requirement 22.5.

### Requirement 15: CLOSED or NOT CLOSED

**User Story:** As a team lead, I want a promise to be called closed only with all four proofs, so that the word means something.

#### Acceptance Criteria

1. THE Hardener SHALL mark a Selected_Hole CLOSED only WHEN the Base_Proof, the Escape_Proof, the Fresh_Proof and the Collateral_Proof all have the result `passed`, and every worktree whose isolation object has `required` true (a worktree in which a test runs; Requirement 16.11) recorded a Proof_Isolation result `enforced` (Requirement 22). The Hardener_Worktree and the apply-check worktree run no test, have `required` false, and do not affect this condition.
2. THE Hardener SHALL mark every other Selected_Hole NOT CLOSED, with exactly one `failing_proof` value (`hardener session`, `attempt check`, `base`, `escape`, `fresh` or `collateral`) that names the first proof in that order that did not pass, and a reason text.
3. THE state function SHALL be a pure function of the four proof results, the session result, the attempt result and the Proof_Isolation results of the Selected_Hole, SHALL be total, and SHALL never return CLOSED for an input in which any of the four proof results is not `passed` or any Proof_Isolation result of a worktree whose isolation object has `required` true is not `enforced`. THE state function SHALL take only Selected_Holes as input: an Unselected_Hole has no state function input and its state is fixed by criterion 6.
4. THE Harden_Command SHALL print a machine-proved CLOSED as `CLOSED (machine-proved, person sign-off pending)` in the printed table, until a person signs off (Requirement 21). This criterion is a presentation rule of the CLI output only: the state stored in the Harden_Record and returned by the state function is the plain `CLOSED` of criteria 1 to 3.
5. FOR ALL runs, every Hole of the input Drill_Record SHALL appear exactly once in the Harden_Record: a Selected_Hole as CLOSED or NOT CLOSED with a reason, and an Unselected_Hole as NOT RUN with the reason `not selected`. No Promise that is not a Hole SHALL appear in the Harden_Record as hardened or in any state.
6. THE Hardener SHALL give every Unselected_Hole the state `NOT RUN` with the reason `not selected`, no failing proof, no session, no Proposed_Diff and the four proofs recorded as `did not run` with the reason `not selected`, and an Unselected_Hole SHALL never be CLOSED or NOT CLOSED.
7. THE Hardener SHALL give a printed `git apply` instruction and a Proposed_Diff file only to a Selected_Hole, and SHALL give a printed `git apply` instruction only to a Selected_Hole that is CLOSED.

### Requirement 16: The harden record

**User Story:** As a judge, I want one self-contained record of what the hardener did and what was proved, so that I can audit it without the console output.

#### Acceptance Criteria

1. THE Harden_Record SHALL be a JSON object with the keys `version` (the string `1`), `repo`, `base_commit`, `spec_folder`, `record_file`, `record_sha256`, `planter_out`, `fresh_requested`, `tests_path`, `started_at`, `ended_at`, `kiro_cli_prefix`, `sessions_started`, `usage`, `headcount`, `escapes`, `isolation_notes`, `promises` and `stopped`.
2. THE `promises` list SHALL hold exactly one object per Hole of the input Drill_Record (every Selected_Hole and every Unselected_Hole), in Promise_Position order, with the keys `promise_id`, `promise_position`, `selected`, `escaped_rabbit_ids`, `session`, `files_written`, `attempt`, `diff_path`, `diff`, `proofs`, `fresh_rabbits`, `guard_refusals`, `isolation`, `state`, `failing_proof` and `reason`. For a Selected_Hole `selected` is `true` and `state` is `CLOSED` or `NOT CLOSED`. For an Unselected_Hole `selected` is `false`, `state` is `NOT RUN`, `reason` is `not selected`, `failing_proof` is `null`, `session.ran` is `not started`, `diff_path` and `diff` are `null`, and `isolation` holds an empty `worktrees` list. THE `failing_proof` of a CLOSED Selected_Hole SHALL be `null`.
3. THE `session` object SHALL hold `ran` (`true`, `false` or `not started`), `reason`, `launched`, `duration_seconds`, `launch_args` (with the prompt replaced by `sha256:<hex>`), `exit_code` and `output_excerpt` (at most 2000 characters).
4. THE `proofs` object SHALL hold the keys `base`, `escape`, `fresh` and `collateral`, each with `result` (`passed`, `failed` or `did not run`), `reason`, and the gate answers (arm, seed, verdict, exit code, executed count, failing test ids, reason) of every Gate_Run of that proof. THE `base` entry SHALL also hold `baseline_runs`, the gate answers (arm, seed, verdict, exit code, executed count) of the unpatched stripped Base_Commit runs of Requirement 11.3.
5. THE `usage` object SHALL hold the Credit_Reading before the first session and after the last, the per-name differences and their sum (`null` WHEN not computable), read with `usage.read_usage` and `usage.credits_used` of the planter, with the reason WHEN a reading could not be made, and a reading that fails SHALL never stop the run.
6. THE Hardener SHALL write the Harden_Record atomically, with `encoding="utf-8"` and `\n` line endings.
7. THE Hardener SHALL provide a loader for the Harden_Record that rejects, with a message that names the key, a record with a missing key (including any key of criterion 2 or of the `isolation` object of criterion 11), a wrong type, a `state` other than `CLOSED`, `NOT CLOSED` or `NOT RUN`, a `CLOSED` state whose four proof results are not all `passed`, a `CLOSED` state with a `selected` value of `false`, a `CLOSED` state in which any worktree of the `isolation` object with `required` true has a Proof_Isolation `result` other than `enforced`, or in which any worktree has a Leak_Scan result other than clean, a `NOT RUN` state with a `selected` value of `true` or a `reason` other than `not selected`, a `selected` value of `false` with a `state` other than `NOT RUN`, or a promise id that appears twice.
8. FOR ALL valid Harden_Records, loading the written text and writing the loaded record SHALL produce text equal to the original (round-trip property).
9. THE Hardener SHALL not change the Record_File, the Planter_Out or any file of the Repo.
10. THE Harden_Record SHALL never contain the text of a witness, and SHALL contain a rabbit patch only inside `escaped_rabbit_ids`-keyed proof entries by rabbit id, and in the `fresh_rabbits` entries as the Fresh_Rabbit's own diff.
11. THE `isolation` object of a promise SHALL hold the key `worktrees`, a list with one object per worktree that the Hardener created for that promise (the Hardener_Worktree and each Proof_Worktree: base, escape, fresh, collateral and apply-check), each with the keys `role` (`agent`, `base`, `escape`, `fresh`, `collateral` or `apply-check`), `required` (a boolean: `true` for a worktree in which a test runs, `false` for the `agent` and `apply-check` worktrees), `path`, `deleted_count`, `deleted_paths` (the first 200), `leak_scan` (`clean` or the first matching path), `isolation_notes` (text) and `proof_isolation`. A record is valid as CLOSED only if every worktree with `required` true has a `proof_isolation.result` of `enforced`. THE `proof_isolation` object SHALL hold `mechanism` (the name of the mechanism that the platform used, or `null`), `platform`, `result` (`enforced`, `denied`, `unavailable`, `compromised` or `not required`), `reason`, `self_test` (the outcome of the pre-run probe of Requirement 22.4), `readable_forbidden_paths` and `writable_paths` (what the boundary allowed, each as a list of path patterns), and `canary_result` (the post-run Sentinel check of Requirement 22.6).
12. THE Hardener SHALL record, WHEN the Proof_Isolation was denied, unavailable or compromised, the failing proof, the `result` and the `reason` in the promise object and SHALL never record `enforced` for a Gate_Run that ran without the boundary.

### Requirement 17: Output, map and apply

**User Story:** As a developer, I want the hardener to propose and prove, and to leave the decision to apply to me.

#### Acceptance Criteria

1. THE Hardener SHALL create nothing in the Out_Folder except the Harden_Record and the per-promise folders of Requirement 10.3.
2. THE Hardener SHALL not change any promise map renderer, SHALL not add a cell state to the promise map, and SHALL not write a Drill_Record, because a map cell is derived from rabbit answers and a closed hole has no rabbit answer of its own.
3. THE Harden_Command SHALL offer no `--apply` option, because the demo proof is the CLOSED result with the computed diff and the fresh rabbit caught, and applying a test to a repository is the user's decision (the printed `git apply` line is the step).
4. WHEN the user applies a Proposed_Diff of a CLOSED Selected_Hole and runs `python -m redrabbit drill` again, THE Hardener's result SHALL hold: the Escaped_Rabbit of that Selected_Hole is CAUGHT by the `examples` or the `full` gate in the new Drill_Record, as the Escape_Proof showed.

### Requirement 18: Reuse and the lane boundary

**User Story:** As a maintainer, I want the hardener built from the existing engine in new modules, so that three lanes can build at the same time.

#### Acceptance Criteria

1. THE Hardener SHALL reuse `worktree`, `containment`, `live`, `headcount`, `drill.live_worktree`, `procguard.exclusive_run`, the seeded pytest gates, `agents.HARDENER`, `agents.guarded_run`, `agents.launch_args`, `agents.parse_agent_line`, `launchfail.launch_failure`, `planter.rules`, `planter.diffcheck`, `planter.usage` and the Planter_Stage, and SHALL duplicate none of them.
2. THE Hardener SHALL place all new code in new modules under `skeleton/redrabbit/hardener/` and its tests under `skeleton/tests/`, and SHALL register the subcommand in a way that edits no Off_Limits_File.
3. THE design SHALL list every Off_Limits_File, and SHALL name each Engine file that the Hardener edits, the exact change and the reason, in one table. THE Hardener SHALL edit no Engine file that is not in that table.
4. THE Hardener SHALL not import from `apps/`, and SHALL import the planter modules at run time only, so that the Hardener's pure modules import and test without the planter present.
5. WHERE the planter package is not present, THE Hardener's pure modules (selection, Attempt_Check, state function, record codec) SHALL import and pass their tests, and THE run-time capability check of Requirement 4.1 SHALL refuse a live run.
6. IF the Proof_Isolation of Requirement 22 needs a change to an Engine file (for example the seeded pytest gate, `procguard`, `gateenv` or `drill.live_worktree`), THEN THE design SHALL list that file, the exact change and the reason in the Engine-file change table of criterion 3, and THE Hardener SHALL edit no such file that the table omits.

### Requirement 19: Offline tests

**User Story:** As a developer, I want the hardener tested without spending credits, so that every change to it is checked on every machine.

#### Acceptance Criteria

1. THE test suite SHALL start no `kiro-cli`. Stand_Ins SHALL play the Hardener_Agent and the planter's breeding agent, as the existing reviewer tests do.
2. THE Stand_In hardener SHALL cover these behaviours, each as a separate test on a real temporary git repository with no git mock: writes a fixed valid test file; writes a valid test file and a second file outside the Tests_Path; modifies an existing test file; writes a test that fails on the base; writes a flaky test (green in some of the three rounds); imports a package that the project lacks; writes `conftest.py`; writes nothing; attempts the hostile reads of criterion 10 (the guard refuses each) and then writes a valid test; writes a source file (the failure is `attempt check`, Requirement 5.8); exits with a launch error; times out.
3. THE Stand_In planter SHALL cover: yields one Fresh_Rabbit that the new test catches; yields one that the new test lets through; yields none; yields a candidate whose patch id equals a rabbit of the Drill_Record; yields a candidate whose patch does not apply (counted in `plant_errors`, Requirement 4.9); attempts the hostile reads of criterion 10.
4. THE tests SHALL use real temporary git repositories and worktrees, and SHALL include a check on a tracked `.kiro/red-rabbit/witnesses/` folder, a tracked `drill-record.json` and a tracked `rabbits.json` in the Base_Commit, to prove that the Leak_Scan and the strip leave none of them in the Hardener_Worktree and in every Proof_Worktree (base, escape, fresh, collateral and apply-check), and that `guarded_run`'s clean-tree check passes.
5. THE test suite SHALL include Hypothesis tests of these Correctness properties: (a) no Selected_Hole is CLOSED unless all four proofs passed; (b) the Proposed_Diff never touches a path outside the New_Test_File path rule; (c) no witness, rabbit patch or planter file is ever inside a Hardener_Worktree; (d) every Hole of the input Drill_Record appears exactly once in the Harden_Record, a Selected_Hole as CLOSED or NOT CLOSED with a reason and an Unselected_Hole as NOT RUN with the reason `not selected`, and no non-Hole Promise appears as hardened; (e) no Unselected_Hole is ever CLOSED and only a CLOSED Selected_Hole gets a printed apply instruction; (f) no Selected_Hole is CLOSED when any worktree of its isolation object with `required` true has a Proof_Isolation result that is not `enforced`.
6. EVERY Hypothesis test that calls git or pytest SHALL use `@settings(max_examples=10, deadline=None)`.
7. THE tests SHALL use only the standard library, `pytest` and `hypothesis==6.150.0`, SHALL pass `encoding="utf-8"` on every `open()` and every file write, SHALL start every subprocess with an argument list, no shell, `encoding="utf-8"` and `errors="replace"`, and SHALL create every throwaway worktree under the system temporary directory.
8. THE tests SHALL pass on Windows 11 with PowerShell and on Linux. THE live acceptance exhibit SHALL be the Cachetools_Exhibit (cachetools v7.2.3) in the folder `apps/line/acceptance-hardener-cachetools/`, run live on WSL2 with Landlock ABI 3 or higher. The Windows AppContainer boundary stays unexercised by that run and by this spec's acceptance.
9. THE test suite SHALL pin each Engine name that the Hardener imports from the planter or the Engine and that is private or that the planter adds, so that a rename in another lane fails loudly.
10. THE offline tests SHALL include, as required tests and not optional ones, a hostile-read test for the Stand_In hardener and a hostile-read test for the Stand_In planter. Each Stand_In SHALL attempt a `read_file` of (a) a witness path, (b) the Record_File path, (c) a path that starts with `~`, (d) a path that holds `$`, (e) a path that holds `%`, and (f) a path derived from the `gitdir:` target of the worktree's `.git` pointer. THE tests SHALL assert that the Kiro hook guard refuses each attempt with exit code 2, that `guard_refusals` of the Harden_Record records the refusals, and that no Selected_Hole is shown as NOT CLOSED with a failing proof of `hardener session` for the refusal alone. THE tests SHALL use Stand_Ins only and SHALL never start the real `kiro-cli`.
11. THE offline tests SHALL include, as required tests, a malicious-test regression suite for the Proof_Isolation. Each case SHALL run a hostile New_Test_File through the real Gate_Run path on a real temporary git repository, SHALL use harmless Sentinels created in the system temporary directory, and SHALL assert that the boundary denied the attempt: a read of a Sentinel placed at the Record_File path; a read of a Sentinel placed at a witness path in the Planter_Out; a read of a Sentinel placed in a rabbit patch location; a read through the worktree `.git` pointer (the `gitdir:` target, and a file in the object store of the Repo, as the pointer resolves them); a read of a path with `~`, `$` or `%`; a write of a Sentinel outside the tests path (into a source file path of the Proof_Worktree, into an existing test file, and into a path outside the Proof_Worktree); a write through the `.git` pointer; and a write into the Proof_Scratch (which SHALL succeed). Each denied case SHALL also assert that the Sentinel is unchanged and that the Hardener did not answer CAUGHT or `passed` because of the attempt.
12. THE offline tests SHALL include a required fail-closed case for each of the results `denied`, `unavailable` and `compromised`: a test double of the boundary that reports the result, and a real hostile test whose canary shows a breach. Each case SHALL assert that the proof is `did not run`, that the Selected_Hole is NOT CLOSED with that failing proof, and that the Hardener ran no unisolated Gate_Run.
13. THE offline tests SHALL include required cases for the Unselected_Holes: a run with `--promise` that names one of two Holes, asserting that the Harden_Record holds both promises exactly once, that the unselected one is `NOT RUN` with the reason `not selected`, that the printed table shows it, and that the Harden_Record loader rejects a `CLOSED` state with `selected` false.
14. THE offline tests SHALL cover each reconciled rule of Requirements 4.9 (planted and rejected fresh candidates counted, `fresh-` ids, `plant_errors`), 5.8 (an agent source write is the failure `attempt check`; a non-empty status before the session or a changed `HEAD` or index is DID_NOT_RUN), 10.4 (apply and byte comparison in a dedicated live worktree) and 11.3 (a Hypothesis-only Attempt passes with an unchanged `examples` count; an Attempt with a plain test function must raise it).

### Requirement 20: The acceptance run

**User Story:** As a judge, I want one real run on a real repository that shows a hole closed and a fresh rabbit caught, so that the claim is not only tested on stand-ins.

#### Acceptance Criteria

1. THE last task of the spec SHALL be a Driver task. The Driver SHALL run it, and neither a Kiro session nor the test suite SHALL run it.
2. THE Driver task SHALL start from the planter's output on the Cachetools_Exhibit (the planter's `plant` and `drill --gates examples full` run, with the planter's own hole-gate result; IF that drill yields no Hole, THEN the Driver MAY add one or two under-tested `docs/index.rst` promises and run `plant` once more), SHALL pick at least one Hole whose Escaped_Rabbit escaped the full suite, and SHALL run `python -m redrabbit harden --repo <cachetools checkout at v7.2.3> --spec <spec folder of the Cachetools_Exhibit> --record <drill-record.json> --planter-out <planter out> --out <new folder> --confirm-credits --promise <hole id> --fresh 1` live on WSL2 with Landlock ABI 3 or higher. The Windows AppContainer boundary stays unexercised.
3. THE Driver SHALL store the output under the new folder `apps/line/acceptance-hardener-cachetools/` with a `README.md` that names the commands, the dates, the Credit_Readings and the result, the `harden-record.json`, the Proposed_Diff, and a screen recording or transcript of the harden run and of the planter run that preceded it, both recorded for the video.
4. THE acceptance run SHALL show at least one Selected_Hole as `CLOSED (machine-proved, person sign-off pending)` with its Escape_Proof passed and at least one Fresh_Rabbit CAUGHT by a New_Test_File.
5. IF the run shows no CLOSED Selected_Hole, THEN THE Driver SHALL record the result as it is, with each failing proof named, and SHALL not edit the record.
6. THE Driver task SHALL not change the cachetools checkout, and SHALL apply no Proposed_Diff to it.
7. THE acceptance folder SHALL hold a checker, `check_acceptance.py`, that reads `harden-record.json` and prints PASS only WHEN a promise is CLOSED with its four proofs `passed`, its `diff_path` file exists, and the Fresh_Rabbit's answers show CAUGHT. A test of the checker SHALL use canned records and no Kiro.

### Requirement 21: Person sign-off

**User Story:** As a judge, I want a person to read the new test, so that "CLOSED" is not only the machine's word.

#### Acceptance Criteria

1. THE acceptance folder SHALL hold a `signoff.md` template that names the maintainer, the Promise_Id, the path of the Proposed_Diff, the questions "does the test check the promise as the spec words it" and "does the test hold a tautology or an assertion that cannot fail", and the lines `signed off by`, `date` and `decision` (`accepted` or `rejected`).
2. THE sign-off SHALL be a separate step that the maintainer performs after the Driver task, and no task, test or Kiro session SHALL fill in the decision.
3. THE README of the acceptance folder SHALL state that CLOSED means machine-proved and that the sign-off decision is recorded in `signoff.md` only.

### Requirement 22: Proof test isolation

**User Story:** As a judge, I want the agent-written tests to run inside a boundary that the operating system enforces, so that a hardener "test" can neither read forbidden material nor change source or output to manufacture a catch.

#### Acceptance Criteria

1. THE Hardener SHALL run every Gate_Run that executes a New_Test_File (every Gate_Run of the Base_Proof, the Escape_Proof, the Fresh_Proof and the Collateral_Proof) inside the Proof_Isolation, and SHALL run no such Gate_Run without it.
2. THE Proof_Isolation SHALL be enforced by the operating system or by a kernel-level or process-level sandbox of the platform, on Windows 11 and on Linux, so that it holds against Python code that runs with the privileges of the user. THE design SHALL name the mechanism for each platform and SHALL state the privileges that it needs.
3. THE Proof_Isolation SHALL deny to the test process every read of Forbidden_Material and of its locations: every witness, every rabbit patch, every rabbit manifest and planter file, the Record_File, the Planter_Out, the Out_Folder, every drill output file, and the Repo outside the Proof_Worktree, including the git directory and the object store of the Repo that the `.git` pointer of the Proof_Worktree names. THE Proof_Isolation SHALL deny every write except to the Proof_Scratch, so that a test cannot change a source file, an existing test file, a New_Test_File, the pytest configuration, the `.git` pointer, or any path outside the Proof_Scratch.
4. BEFORE the first Gate_Run of each proof, THE Hardener SHALL run a self-test of the Proof_Isolation that attempts, with Sentinels, one read and one write that the boundary must deny and one write into the Proof_Scratch that it must allow, and IF a denied operation succeeds or the allowed one fails, THEN the Proof_Isolation SHALL count as `unavailable`.
5. IF the Proof_Isolation is denied by the platform, is unavailable on the platform, fails its self-test, or is found compromised (Sentinel or canary evidence that a read or a write crossed the boundary, or a mechanism error during the run), THEN THE Hardener SHALL answer DID_NOT_RUN for that proof, SHALL give the reason `proof isolation <denied|unavailable|compromised>: <detail>`, SHALL run no Gate_Run of that proof without the boundary, SHALL discard every answer of that proof including a CAUGHT answer, and SHALL show the Selected_Hole as NOT CLOSED with the failing proof that names that proof. THE Hardener SHALL NOT fall back to an unisolated run.
6. THE Hardener SHALL place a Sentinel canary at the location of each kind of Forbidden_Material and in the source of each Proof_Worktree before each Gate_Run and SHALL check after the run that every canary is unchanged. THE canary check SHALL be an additional detector and SHALL NOT replace the boundary of criterion 3.
7. THE Hardener SHALL NOT count as Proof_Isolation an AST denylist of the test source (Requirement 8.6 and 9.3 remain as Attempt_Check rules and are not isolation), a pre-run scan of the test text, or a post-run snapshot or diff of the worktree.
8. THE Hardener SHALL apply the deletion of Requirement 6.3 and the Leak_Scan of Requirement 6.5 to every Proof_Worktree (the worktrees of the Base_Proof, the Escape_Proof, the Fresh_Proof and the Collateral_Proof, and the apply-check worktree of Requirement 10.4) as well as to the Hardener_Worktree, before the first Gate_Run in it. IF the Leak_Scan finds a match in a Proof_Worktree, THEN THE Hardener SHALL answer DID_NOT_RUN for that proof with the reason `forbidden material on disk: <first path>`.
9. THE Harden_Record SHALL hold, for every worktree, the Proof_Isolation facts of Requirement 16.11 and 16.12.
10. IF the Proof_Isolation needs a change to an Engine file, THEN THE design SHALL list that file in its Engine-file change table (Requirement 18.3 and 18.6) with the exact change and the reason, and THE Hardener SHALL change no Engine file that the table omits.
11. THE offline tests of Requirement 19.11 and 19.12 SHALL be required, and the spec SHALL NOT be complete until they pass on Windows 11 and on Linux. The Linux boundary is Landlock ABI 3 or higher with namespaces and seccomp (`isolation_linux.py`, no `bwrap`), exercised live on WSL2 by the acceptance run on the Cachetools_Exhibit (cachetools v7.2.3, Requirement 20). The Windows AppContainer boundary stays unexercised, and no result of this spec claims it.
12. THE Proof_Isolation SHALL be such that the gate reads the sandboxed process's own exit status, and that process cannot open, trace, read the memory of or signal the gate. WITHOUT an enforced Proof_Isolation every proof stays `did not run`; there is no interim boundary.
13. THE Hardener SHALL judge no Attempt, and the Proof_Isolation SHALL count as `unavailable`, until the import check classifies the origin of a held module without reading any state that Python code in the test process can rebind (for example the identity of the module file, taken through a function that the plugin captured when it loaded, compared with the identities that the gate recorded before the run), and the probes of review 2 (N1) are refused under the real boundary with the shadow copy outside the tree and with the copy written into the Proof_Scratch. THE Hardener SHALL NOT state that the Proof_Isolation closes the reach of tree code that runs inside the judged process. The class of attacks in which test code rebinds names to defeat that check is closed by two measures that do not read state of the test process. (a) A copy that already exists outside the tree (site-packages, the user site, a `.pth` target, an editable finder): THE Hardener SHALL compute in the gate process, before each run, the paths of every copy of a held name under the roots that the boundary grants (`held_masks`: each `sys.path` folder, `<name>/`, `<name>` with every importable suffix, `.pth`, `__editable__*` and `.egg-link`), and on Linux THE Proof_Isolation SHALL cover each one in the sandbox with an empty read-only folder or `/dev/null` before Landlock forbids the mount operations, so that the test cannot uncover it; IF a mask cannot be made THEN the run SHALL be DID_NOT_RUN; and the self-test SHALL try `open` and `find_spec` on each held name with every readable root on `sys.path`, and ask every `sys.meta_path` finder the interpreter starts with for each held name, and count any hit outside the tree as `unavailable`. (b) A copy that the test writes itself: THE Attempt_Check SHALL refuse, before any run, a New_Test_File that holds anywhere in the file (function bodies included) `exec`, `eval`, `compile`, `__import__`, `getattr` or `setattr` with a name that is not a literal, `importlib`, `runpy`, `types`, `ctypes`, `gc`, `builtins`, a write to `sys.path` or `sys.modules`, a file write, or a callee that is not on the pinned reviewed list (`hardener/bodycheck.py`); this is an Attempt_Check rule and not isolation (criterion 7). The import check plugin SHALL only veto: THE gate SHALL answer ESCAPED only WHEN the boundary is enforced, the exit status is green and the plugin raised no veto, and a missing or malformed plugin report SHALL give DID_NOT_RUN. Linux has two layers against a copy outside the tree (the OS mask of measure (a) and the body allowlist of measure (b)). Windows has one layer: proved absence plus the body allowlist, with no mask, no ACL change, no `icacls` grant and no AppContainer change for this purpose. On Windows: (c) THE judged pytest SHALL run in isolated mode (`-I`: no user site, no `PYTHON*` variable) and, once pytest and Hypothesis are imported, with its import roots limited to the standard library, the tree, the judge folder and the folders that hold the modules imported by then (pytest, Hypothesis and their dependencies) and with no `sys.meta_path` finder beyond the three standard ones; (d) the self-test probe SHALL run `open`, `PathFinder.find_spec` and a case-insensitive listing for every held name over every import root the interpreter starts with, every interpreter root of the plan, the user site, every folder that a `.pth` or `.egg-link` file in one of them names, every `.pth`, `.egg-link` and `__editable__*` entry that names the module, and SHALL ask every `sys.meta_path` finder the interpreter starts with for every held name, through links; any hit outside the tree, a replaced `__import__` at start, or a probe that does not report the held names SHALL count as `unavailable` (DID_NOT_RUN); (e) the self-test SHALL be bound to the run: the probe reports the interpreter's start state (executable, prefixes, `sys.path`, the `sys.meta_path` and `sys.path_hooks` finders, `__import__`), the gate checks again at each launch that the executable, the interpreter roots and the gate-side scan of the held names are unchanged, and the judge bootstrapper refuses to start pytest when its own start state differs from the probe's; a difference SHALL give DID_NOT_RUN; (f) only when (d) proved absence and (e) held for every launch of the Gate_Run SHALL the facts of an `enforced` run carry the reason `no-outside-copy` (`isolation.NO_OUTSIDE_COPY`). Any `enforced` run off Linux whose absence was not proven (for example a probe that reported no start state) SHALL carry `OUTSIDE_COPY_NOT_ENFORCED`, and its ESCAPED answer SHALL NOT count for the merge rule (`isolation.counts_for_merge`).

### Requirement 23: A venv interpreter inside the Windows boundary

**User Story:** As a developer checking my own pipeline on Windows, I want the proof boundary to start with the interpreter of my project's virtual environment, also when that environment sits under a cloud-synced folder, so that a proof is judged instead of `did not run`, and so that a failing self-test says why.

#### Acceptance Criteria

1. WHEN THE Hardener decides on Windows whether an interpreter root needs a grant, THE decision SHALL count only an access control entry whose principal is exactly `ALL APPLICATION PACKAGES` (`S-1-15-2-1`), at the start of the entry (after the path on the first line of the `icacls` output or after the indentation), with nothing before it except an optional exact `APPLICATION PACKAGE AUTHORITY\`. An entry of any other package SID (for example a stale `S-1-15-2-1…` entry of an earlier run), a deny entry, an inherit-only entry for the folder itself, an entry that does not reach every file and folder below it, or a right without read and execute SHALL NOT count, and the root SHALL then be granted read and execute for the run's package SID. A line that names the principal but is not exactly such an entry (for example `EVIL\ALL APPLICATION PACKAGES`, `DOM\x ALL APPLICATION PACKAGES` or `xAPPLICATION PACKAGE AUTHORITY\ALL APPLICATION PACKAGES`), any group of that principal that holds `DENY` (alone or with rights, for example `(DENY,RX)` or `(RX,DENY)`), and any word or group that the decision does not know SHALL make the decision "not readable".
2. THE grants of a run SHALL stay as narrow as before: read and execute on the interpreter roots, the tree and the judge folder, modify on the scratch only, and no grant on the home folder, the user profile, a cloud-sync root or any parent of a root. Every grant SHALL still be written to the journal before it is made and removed in `finally`.
3. WHEN the self-test probe ends without a report, THE self-test reason SHALL hold the exit status and, if the probe wrote to standard error, a short tail of it (at most 160 characters, one line) with every home path, every absolute path and every user name scrubbed: a quoted string that holds a path separator replaced as one path (spaces included), then the identity half of `output.scrub_text` (`output.scrub_identity`, the same home path forms and user names; the report redaction of `scrub_text` is not applied because it also hides plain words such as `pyvenv`), then the record path scrub (`_no_paths`), then every other word that holds a path separator. The whole tail SHALL be left out, and the reason SHALL stay the old reason with the exit status only, WHEN an unquoted path word does not end its line (a space, a quote or a bracket may have cut a path with spaces), WHEN the scrubbed tail still holds a plain word between two path parts, or WHEN the tail cannot be scrubbed or still holds a home path, a user name or a private term of the allow list. A line that the window of standard error cuts SHALL be dropped.
4. THE change SHALL weaken no check: an unavailable, denied or failed boundary stays fail closed, and the self-test still passes only on a full clean report.
5. THE tests of this requirement SHALL replace the Windows OS layer with fakes and SHALL NOT create an AppContainer profile, run `icacls` or need `RR_NATIVE_WINDOWS_ISOLATION`. The real run on Windows is a Driver step.
6. ON Windows, every test that drives the real Windows boundary (every test of `skeleton/tests/test_harden_isolation_malicious.py` and `skeleton/tests/test_harden_pipeline.py::test_end_to_end_with_the_real_boundary_and_a_valid_stand_in_test`) SHALL be skipped unless `RR_NATIVE_WINDOWS_ISOLATION=1` is set, exactly as `TestRealWindowsIsolation`, because it creates a real AppContainer profile and real ACL entries. On Linux these tests SHALL run as before and SHALL still fail, never skip, when the boundary is unavailable (Requirement 22.11).
