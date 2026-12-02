# Requirements Document

## Introduction

This spec lets Red Rabbit make its own rabbits. Today `python -m redrabbit drill` runs diffs that a person wrote. The new command, `python -m redrabbit plant`, reads a Kiro spec and treats each acceptance criterion as a promise. For each promise it has a Kiro agent write a held-out witness test, has a second Kiro agent try candidate changes aimed at individual promises, records the witness checks for each candidate, and writes a Rabbit_Folder that `python -m redrabbit drill --rabbits` consumes with no change.

The point of the feature is the per-promise evidence. Every rabbit that reaches `rabbits.json` has broken its own promise's witness, has left every other promise's witness green, and carries a quote of the criterion clause that it breaks. A promise for which no such rabbit exists is reported as NOT TESTED with the reason, never as covered.

The spec builds on `skeleton-core` (parser, records, worktree manager, seeded pytest gates, headcount), `containment` (live list, hardened gate environment, `procguard`, `guarded_run`, the machine-wide turn), `gates` (the Gate protocol, the reviewer gate) and `slice` (the rabbit manifest, the drill command, the promise map). The engine pieces already exist. This spec adds the orchestration, three checks (the test-path rule, the source rule, the proof) and two files (`planter-record.json`, the `witnesses/` folder).

### Background

- The slice manifest loader (`manifest.parse_manifest`) accepts exactly three string keys per entry: `diff`, `criterion` and `description`. It rejects any extra key and any `*.diff` file that has no entry. Everything else that the planter knows about a rabbit therefore goes into `planter-record.json`.
- `manifest.load_rabbits` globs `*.diff` in the top level of the Rabbit_Folder only. A subfolder of the Rabbit_Folder is never read as a rabbit.
- `outfiles.write_text_file` refuses text that holds a carriage return. A diff of a file with CRLF line endings holds carriage returns, so the planter needs a byte-exact writer for diffs.
- `agents.launch_args` already puts `--v3` right after `chat`, because the V2 engine of kiro-cli 3.5 cannot load project agents headless. `agents.guarded_run` is the only code that starts an agent. It answers DID_NOT_RUN when the preflight probe fails, when the Kiro hook never fires, and when no `AGENT:` line appears.
- `procguard.run_contained` holds the machine-wide run lock on Windows. `agents.guarded_run` does not take that lock today.
- `headcount.run_headcount` takes a `DrillRecord`. It checks leftover worktrees, refs that reach a rabbit patch, the live list, containment, remotes, the repository files and the planted count against the rabbit count.
- The sample B repository (`red-rabbit-sample-b`) tracks hand-written witnesses in `.kiro/red-rabbit/witnesses/` and `.kiro/red-rabbit/v2/`, next to its tests in `tests/`. A witness writer that runs in an unstripped checkout of that repository would see them.
- A previous drill of sample B showed that the example tests and the property tests each let rabbits through. The planter exists to find such holes with rabbits that no person chose.
- A probe of `kiro-cli` 3.5.0 on 22 Nov 2026 (`chat --v3 --no-interactive --agent <name> --trust-tools=read_file`) showed the following. The write tools are `fs_write` (payload keys `path` and `text`) and `str_replace` (keys `path`, `oldStr`, `newStr` and `replace_all`). The `read_file` payload holds `path`, `offset` and `limit`. One `allow` rule on the scratch folder approves both write tools with only `read_file` trusted. A `read_file` of a `~` path to a file outside the worktree succeeded. Kiro wrote no workspace path of its own. A write that the guard refused left the file absent and printed `[tool] status: Failed: Write File` on stderr, and `kiro-cli` still exited with code 0. No `kiro` process was alive after the exit. The model quoted the hook's refusal text with a garbled character on Windows, an encoding defect of the guard's refusal text that is outside this spec, so no check of the Planter reads the text of a refusal beyond its prefix `red-rabbit:` and the status line.

### Scope

In scope: the `plant` subcommand; the witness writer; the planter agent; the test-path rule and the source rule; the diff check; the four proofs; the Rabbit_Folder output; `planter-record.json`; controls; the cost record; the NOT TESTED cell state in the promise map; offline tests with stand-in executables; the driver's acceptance run on sample B and the separate person sign-off.

Out of scope: a hardener, guard rabbits, the hosted report and its "spot the rabbit" mode, any change to the promise parser or to the pytest gates, installing containment, any Kiro login handling, and any verification that a bug shape label is correct.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **Planter**: the Engine code that this spec adds. It runs the witness stage, the breeding stage and the proof stage.
- **Plant_Command**: the `plant` subcommand of `python -m redrabbit`.
- **Repo**: the git repository named by `--repo`.
- **Base_Commit**: the 40-character SHA that `HEAD` of the Repo names when the Plant_Command starts.
- **Spec_Folder**: the folder named by `--spec`, a path inside the Repo that holds a Kiro spec.
- **Requirements_File**: the file `requirements.md` of the Spec_Folder, read from the Base_Commit with `git show`.
- **Promise**: one acceptance criterion of the Requirements_File as `parser.parse_requirements` returns it: an id, the verbatim text and the source line.
- **Promise_Id**: the id of a Promise. **Promise_Position**: the 1-based position of a Promise in the Requirements_File.
- **Selected_Promise**: a Promise that the run covers: every Promise, or the Promises named by `--promise`.
- **Out_Folder**: the folder named by `--out`. It is the Rabbit_Folder of the slice and holds `rabbits.json`, `*.diff`, `planter-record.json`, `witnesses/`, `rejected/` and `controls/`.
- **Rabbit_Manifest**: `rabbits.json` in the Out_Folder, in exactly the slice format: an object with the key `rabbits` and a list of objects with the three string keys `diff`, `criterion` and `description`.
- **Planter_Record**: the file `planter-record.json` in the Out_Folder.
- **Witness_Folder**: the folder `witnesses/` in the Out_Folder. **Rejected_Folder**: the folder `rejected/` in the Out_Folder. **Controls_Folder**: the folder `controls/` in the Out_Folder, a second Rabbit_Folder.
- **Witness**: a pytest file that tests one Promise and no other. **Witness_File**: the file as a Witness_Agent wrote it.
- **Valid_Witness**: a Witness that passes the checks of Requirement 7.
- **Witness_Agent**: the Kiro agent that writes a Witness. **Planter_Agent**: the Kiro agent that breeds candidates.
- **Kiro_Session**: one launch of `kiro-cli` through `agents.guarded_run`.
- **Test_Path_Rule**: the pure function from a repository-relative path to true or false that says whether the path is a test path (Requirement 5).
- **Source_Rule**: the pure function from a repository-relative path to true or false that says whether a rabbit may change the path (Requirement 8).
- **Stripped_Worktree**: a throwaway worktree of the Base_Commit from which every path that the Test_Path_Rule calls a test has been deleted from the disk before a Kiro_Session starts or a Witness runs in it.
- **Scratch_Folder**: the one folder inside a Stripped_Worktree that an agent may write to. It is the only write root in the agent config, and its name is `.red-rabbit-scratch`.
- **Scratch_Store**: a folder under the system temporary directory, with a random name, in which the Planter keeps Witness_Files, Promise_Cards and the base copies of Source_Rule files while the run lasts.
- **Candidate**: one set of edited copies of Source_Rule files in one Candidate_Slot that a Planter_Agent proposes, with its Claim. The Planter computes the diff of a Candidate from the edited copies; the agent never writes a diff.
- **Candidate_Slot**: the folder `candidate-<k>/` inside the Scratch_Folder, with `k` from 1 to the value of `--per-promise` (a Control session has the one slot `candidate-1`). A slot holds copies of Source_Rule files at their repository paths.
- **Claim**: the fields that a Planter_Agent gives with a Candidate: the slot name (`candidate`), the Bug_Shape, the shape reason (for `other`), the situation (one line) and the Clause_Quote.
- **Bug_Shape**: one of the 15 names of the ManySStuBs4J taxonomy (Karampatsis and Allamanis, MSR 2020) as used for Python in PySStuBs, or `other`: `change_identifier_used`, `change_numeric_literal`, `change_boolean_literal`, `wrong_function_name`, `same_function_more_args`, `same_function_less_args`, `same_function_change_caller`, `same_function_swap_args`, `change_binary_operator`, `change_unary_operator`, `change_operand`, `more_specific_if`, `less_specific_if`, `missing_raise`, `delete_raise`, `other`.
- **Clause_Quote**: a single-line text that the Planter_Agent gives as one contiguous span of one line of the Criterion_Body, copied character for character, as the words of the Promise that the Candidate breaks.
- **Criterion_Body**: the Promise text without the list number, the id marker, the title that follows the marker (the text through the closing `**` WHEN the marker is bold) and the one separator (`-`, an en dash, an em dash or `:`) with its spaces; every further line of the Promise text stays whole.
- **Promise_Card**: the file `card.json` that a Witness_Agent writes into the Scratch_Folder before `witness.py`: a JSON object `{"situations": [...]}` that lists the situations of one Promise. A valid card is stored as `card_w<Promise_Position>.json`.
- **Read_Root**: the root of the Stripped_Worktree of a Kiro_Session, outside which the Kiro hook refuses every read.
- **Diff_Check**: the pure check that parses a Candidate diff and accepts or refuses it (Requirement 8).
- **Proof**: the four checks of Requirement 10: the patch applies, the own Witness fails, every other Valid_Witness passes (isolation), and the Base_Commit passes every Valid_Witness.
- **Rabbit**: a Candidate that passed the Diff_Check, the Clause_Quote check, the history check of Requirement 8.12 and the Proof. Only a Rabbit goes into the Rabbit_Manifest.
- **Collateral**: a Candidate that passed the Diff_Check and whose own Witness fails, but that also makes the Witness of another Promise fail.
- **Rabbit_Id**: `p<Promise_Position>-<sanitized Promise_Id>-r<k>`, where the sanitized id is the Promise_Id with each character outside `A-Za-z0-9._-` replaced by `-`, cut to 80 characters, and `k` is the number of the Candidate_Slot of the Candidate. A Rabbit_Id matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`.
- **Promise_State**: `valid rabbits` or `NOT TESTED`. A NOT TESTED state carries one reason code from: `not selected`, `no witness`, `witness invalid`, `no rabbit bred`, `all rabbits collateral`, `did not run`.
- **Control**: a loud control or a clean control (Requirement 13). A loud control is an edit that is intended to break its Promise in an obvious way. A candidate clean control is an edit that is intended to preserve behaviour; its semantic status remains unverified.
- **Credit_Reading**: the text that the `/usage` command of `kiro-cli` shows, with the named credit figures parsed from it when they can be parsed.
- **Turn**: the machine-wide run lock that `procguard.run_contained` holds while a contained command runs.
- **Headcount_Record**: the `DrillRecord` that the Planter builds in memory to feed `run_headcount`.
- **Stand_In**: a small Python script that plays `kiro-cli` in tests. No test starts the real `kiro-cli`.
- **Drill_Command**: the `drill` subcommand of `python -m redrabbit`.
- **Driver**: the person who runs the tasks that start `kiro-cli`. **the maintainer**: the person who signs off each escape (Requirement 17).
- **Acceptance_Run**: the run on sample B described in Requirement 17.

## Requirements

### Requirement 1: The plant subcommand

**User Story:** As a developer, I want one command that makes the rabbits for my spec, so that I do not write bugs by hand.

#### Acceptance Criteria

1. THE Plant_Command SHALL accept `--repo`, `--spec` and `--out` as required arguments.
2. THE Plant_Command SHALL accept `--confirm-credits` as a flag, `--per-promise` as an optional integer, `--promise` as an optional repeatable Promise_Id, `--controls` as a flag and `--kiro-cli` as an optional command prefix of one or more arguments.
3. WHERE `--per-promise` is not given, THE Plant_Command SHALL use the value 3.
4. WHERE `--kiro-cli` is not given, THE Plant_Command SHALL use the command prefix `["kiro-cli"]`, and WHERE it is given, THE Plant_Command SHALL read it as the Drill_Command reads it (an argument-list option that takes every following argument up to the next option).
5. THE Plant_Command SHALL be registered in the argument parser of `python -m redrabbit`, so that `python -m redrabbit --help` lists `plant` next to `replay`, `drill` and `render`.
6. IF `--per-promise` is not an integer from 1 to 10, THEN THE Plant_Command SHALL exit with code 2 and print a message that names the value.
7. IF `--promise` names a Promise_Id that the Requirements_File does not hold, or names the same Promise_Id twice, THEN THE Plant_Command SHALL exit with code 2 and print a message that names the value and the Promise_Ids that exist.
8. IF `--kiro-cli` is given with no argument or with an empty argument, THEN THE Plant_Command SHALL exit with code 2 and print a message that names `--kiro-cli`.
9. THE Plant_Command SHALL resolve the Repo and the Base_Commit, and SHALL read and parse the Requirements_File, with the same Engine functions and the same exit code 2 messages as the Drill_Command (a Repo that is not a git working tree, a missing Requirements_File, no Promise, a repeated Promise_Id, a Spec_Folder outside the Repo).
10. WHERE `--promise` is not given, THE Plant_Command SHALL select every Promise, and WHERE it is given, THE Plant_Command SHALL select only the named Promises.

### Requirement 2: The credits gate and the plan

**User Story:** As a team lead, I want the command to refuse to spend credits until I confirm, so that a mistyped command costs nothing.

#### Acceptance Criteria

1. IF every input check of Requirement 1 has passed and `--confirm-credits` is absent, THEN THE Plant_Command SHALL print the plan, print the line `plant starts kiro-cli and costs credits. Nothing was started. Run it again with --confirm-credits to confirm.`, and exit with code 2.
2. THE plan SHALL name the Repo, the first 12 characters of the Base_Commit, the Spec_Folder, the Selected_Promise ids, the value of `--per-promise`, whether `--controls` is set, the command prefix of `--kiro-cli`, and the estimate `at most <S> Kiro sessions`.
3. THE estimate S SHALL be 2 times the number of Selected_Promises (one Witness_Agent session and one Planter_Agent session per Selected_Promise), plus 2 WHERE `--controls` is set, and the plan SHALL also name 2 Credit_Readings as separate from the sessions.
4. IF `--confirm-credits` is absent, THEN THE Plant_Command SHALL start no `kiro-cli` and no pytest, create no worktree, register no live entry, and create nothing in or under the Out_Folder.
5. IF the Out_Folder exists and holds any entry, or exists and is not a folder, THEN THE Plant_Command SHALL exit with code 2 and print a message that names the Out_Folder and asks for a new or empty folder.
6. IF the Out_Folder, after resolving relative segments and symbolic links, is the Repo or lies inside the Repo, THEN THE Plant_Command SHALL exit with code 2 and print a message that names both paths.
7. THE Plant_Command SHALL run its checks in the order: Requirement 1, the Out_Folder checks of criteria 5 and 6, the credits gate of criterion 1, then the containment check of Requirement 3.
8. WHEN the run completes, THE Plant_Command SHALL print the promise table (one line per Promise with its Promise_State, its reason code and the number of Rabbits) and a final line that names the Out_Folder, the number of Rabbits written and the number of Kiro sessions started.

### Requirement 3: Containment, the turn and the headcount

**User Story:** As a judge, I want the planter to run inside the existing containment, so that no rabbit can reach a real branch while the planter breeds them.

#### Acceptance Criteria

1. WHEN the credits gate has passed, THE Planter SHALL call `containment.verify` for the Repo before the first worktree is created, and IF it raises a `ContainmentError`, THEN THE Plant_Command SHALL exit with code 1, print the message of the error, and start no Kiro_Session and no pytest.
2. THE Planter SHALL record the remote snapshot with `containment.snapshot_remotes` and the repository file snapshot with `guardscratch.snapshot_sha256` before the first worktree is created.
3. THE Planter SHALL create every worktree (Stripped_Worktrees, witness validation worktrees, the base-commit check worktree, proof worktrees and control worktrees) through the live-listed worktree mechanism of `drill.py`, so that each worktree is on the live list before any patch is applied and until its removal is confirmed.
4. THE Planter SHALL start every Kiro_Session through `agents.guarded_run`, with the Kiro hook installed in the session worktree.
5. WHILE a Kiro_Session runs, THE Planter SHALL hold the Turn, and THE Planter SHALL release the Turn before the next pytest run or Kiro_Session starts.
6. THE Planter SHALL run every pytest run through `procguard.run_contained` with the environment of `gateenv.build_gate_env`.
7. WHEN the run ends or raises, THE Planter SHALL attempt to remove every worktree that it created and that still exists, attempting each path even when an earlier removal failed, and SHALL capture each `WorktreeRemoveError` with its path.
8. WHEN every worktree is removed or its removal has failed, THE Planter SHALL build the Headcount_Record, with one `CodeRabbit` for every Candidate and every Control whose diff was tried in a worktree, whether the patch applied or not, `planted_count` equal to the number of those whose patch applied, every one whose patch did not apply listed both in `plant_errors` and in `skipped_rabbit_ids`, and every worktree path, and SHALL run `run_headcount` on it. A Candidate or Control that was refused before any worktree was created for it SHALL have no `CodeRabbit`.
9. THE Planter SHALL store the figures of the headcount (planted count, counted-back count, result and message) in the Planter_Record.
10. IF a removal failed, or `run_headcount` raises a `HeadcountError`, THEN THE Plant_Command SHALL write the Planter_Record, SHALL write no `rabbits.json`, no `*.diff`, no Witness_Folder and no Controls_Folder, SHALL print each error and the path of the Planter_Record, and SHALL exit with code 1.
11. THE Planter SHALL write no file into the Repo, change no git configuration and install no containment.
12. WHEN the run completed and the headcount passed, THE Plant_Command SHALL exit with code 0, whatever mix of Promise_States the run holds.

### Requirement 4: Kiro launches

**User Story:** As a developer, I want every Kiro launch to be the same safe, headless launch, so that a failed launch is never mistaken for a model's decision.

#### Acceptance Criteria

1. THE Planter SHALL build the arguments of every Kiro_Session with `agents.launch_args`, so that the argument list is the `--kiro-cli` prefix, then `chat`, then `--v3` immediately after `chat`, then `--no-interactive`, `--agent <name>`, `--trust-tools=read_file` and the prompt.
2. THE Planter SHALL pass `--trust-tools=read_file` only, SHALL never pass `--trust-all-tools` or `-a`, and SHALL start every process with an argument list and no shell.
3. IF a Kiro_Session fails to launch (a non-zero exit code with no model output, an agent-not-found error, a login error, an unknown option, a failed preflight probe, or a Kiro hook that never fired), THEN THE Planter SHALL answer DID_NOT_RUN for that stage of that Promise with a reason that quotes the error line (cut at 300 characters) and the exit code.
4. IF a Kiro_Session answers DID_NOT_RUN, THEN THE Planter SHALL use none of its output, SHALL never count it as a model decision (no witness written, no rabbit bred), and SHALL show the Promise as NOT TESTED with the reason code `no witness` (Witness_Agent) or `did not run` (Planter_Agent), and this includes the case of criterion 11.
5. IF a Kiro_Session runs longer than 600 seconds, THEN THE Planter SHALL stop its process tree and answer DID_NOT_RUN with the reason `timed out after 600s`.
6. THE Planter SHALL build the Witness_Agent and the Planter_Agent as `agents.AgentSpec` values, with the tools `read` and `write`, the trusted tool `read_file`, exactly one `fs_write` rule with the effect `allow` on the Scratch_Folder, the rule `{capability: shell, match: ["*"], effect: deny}`, and `shell`, `web` and `subagent` in `excludedTools`.
7. THE Planter SHALL write each agent config with `agents.write_config` into the Stripped_Worktree of the session, so that the agent can write only inside its Scratch_Folder and can read the rest of the worktree.
8. THE Planter SHALL record the output of `git status --porcelain` of the Stripped_Worktree immediately before each Kiro_Session and again immediately after it, and IF the two outputs differ in any entry outside the Scratch_Folder, THEN THE Planter SHALL answer DID_NOT_RUN for that session with a reason that names the changed path and SHALL use none of its output.
9. THE prompt of each agent SHALL end with the instruction to print the closing line `AGENT: <agent name> <one-line summary>` last.
10. THE Planter SHALL count a Kiro_Session as started when `agents.guarded_run` launched the agent process, including a session that then timed out or answered DID_NOT_RUN, and SHALL not count a session that was refused before the launch.
11. IF a Kiro_Session ran, a file that its prompt asked for is missing, and its output holds a refusal line that starts with `red-rabbit:` or a line that reports a write tool with `status: Failed`, THEN THE Planter SHALL answer DID_NOT_RUN for that session with a reason that quotes the matching line (cut at 300 characters), SHALL use none of its output, and SHALL NOT read the refusal as a decision of the model, because `kiro-cli` exits with code 0 when a tool is denied.
12. WHILE a Kiro_Session of a Witness_Agent, a Planter_Agent or a Control runs, THE Kiro hook SHALL answer a `read_file` call with exit code 0 only WHEN the `path` field of the payload is a non-empty string with no leading or trailing whitespace, its first component does not start with `~`, it holds no `$` and no `%`, it is joined, WHEN relative, only to an absolute working directory, it resolves by real path inside the Read_Root, and the path exists, and THE Kiro hook SHALL answer every other `read_file` call with exit code 2.
13. WHERE a Kiro_Session is of a Witness_Agent, a Planter_Agent or a Control, THE Planter SHALL start it through the default mode of `agents.guarded_run`, which runs the agent process through `procguard.run_contained`.
14. IF the contained run of criterion 13 raises a `ContainError`, THEN THE Planter SHALL answer DID_NOT_RUN for that session with a reason that quotes the error, and IF a process of the session tree is still alive after the session ended, THEN THE Planter SHALL record an escape for that session in the Planter_Record, SHALL start no further Kiro_Session, and SHALL show each stage after the stop as `did not run`.

### Requirement 5: The test-path rule and the stripped worktree

**User Story:** As a judge, I want the witness writer to be unable to see the project's tests, so that a witness is written from the spec and the source alone and stays held out.

#### Acceptance Criteria

1. THE Test_Path_Rule SHALL be a pure function of one repository-relative path, with `\` read as `/` and letter case ignored, that reads no file, no environment variable and no git state.
2. THE Test_Path_Rule SHALL call a path a test path WHEN any directory component of the path is `tests`, `test`, `testing`, `__tests__`, `.hypothesis` or `.pytest_cache`.
3. THE Test_Path_Rule SHALL call a path a test path WHEN the file stem starts with `test_` or `test-`, ends with `_test` or `-test`, or equals `test`, `tests` or `conftest`, whatever the extension.
4. THE Test_Path_Rule SHALL call a path a test path WHEN the path lies under `.kiro/red-rabbit/`, so that witnesses and cards of an earlier drill are never visible to a Witness_Agent or a Planter_Agent.
5. THE design MAY add test path patterns to the Test_Path_Rule and SHALL NOT remove any pattern of criteria 2 to 4.
6. WHEN the Planter prepares a Kiro_Session of a Witness_Agent or a Planter_Agent, THE Planter SHALL create a fresh Stripped_Worktree of the Base_Commit, SHALL delete from the disk every file and every folder, tracked or untracked, that the Test_Path_Rule calls a test path (a folder with its whole content), and SHALL create the Scratch_Folder after the deletion.
7. WHEN the deletion is done, THE Planter SHALL walk the Stripped_Worktree on the disk (skipping the `.git` entry), and IF the walk finds any path that the Test_Path_Rule calls a test path, THEN THE Planter SHALL start no Kiro_Session and SHALL answer DID_NOT_RUN for that stage with a reason that names the first such path.
8. THE Planter SHALL leave the Spec_Folder and every source file in the Stripped_Worktree, so that the agent can read the spec and the source.
9. FOR ALL file trees, after the deletion of criterion 6, THE Test_Path_Rule SHALL call no path of the Stripped_Worktree a test path.
10. THE Planter_Record SHALL list the number of deleted paths and the first 200 of them, per Stripped_Worktree kind (`witness`, `planter`, `validity` and `proof`), and SHALL carry an `isolation_notes` text that states what the deletion does not cover: the link of the worktree's `.git` entry to the Repo, and example code inside the docstrings of source files, and that states the probe result that on `kiro-cli` 3.5.0 (22 Nov 2026) a `read_file` of a `~` path outside the worktree succeeded and returned the file content before the read check of Requirement 4.12 existed.
11. THE Planter SHALL enforce the isolation of criteria 6, 7 and 13 by the content of the disk and SHALL NOT rely on an instruction in a prompt.
12. WHEN the Planter has deleted the test paths of criterion 6 from a Stripped_Worktree of a Kiro_Session, THE Planter SHALL delete every entry under `.kiro/hooks/` that the Base_Commit holds from that worktree, before the Kiro hook of the session is installed and before the first status snapshot of Requirement 4.8, and SHALL record the first 200 deleted paths in the Planter_Record.
13. THE Planter SHALL run every Witness (the validity runs, the combined runs, the Proof runs and the Control runs) in a worktree that it has stripped: after the worktree is created (for a Proof worktree, after the patch is applied) and before `.rr-witness/` and the Witness_File are written, THE Planter SHALL delete every path that the Test_Path_Rule calls a test path, as in criterion 6. IF the deletion fails with a `StripError`, THEN THE Planter SHALL answer DID_NOT_RUN for that run. The `examples` arm and the `full` arm of a clean Control SHALL run on the patched worktree without this deletion. THE Planter_Record SHALL list the deleted paths of these runs under the kinds `validity` (validity and combined runs) and `proof` (Proof and Control runs).

### Requirement 6: The witness writer

**User Story:** As a developer, I want one held-out test per promise, written from the spec and the source, so that each rabbit can be checked against the promise it claims to break.

#### Acceptance Criteria

1. FOR EACH Selected_Promise, THE Planter SHALL run one Witness_Agent Kiro_Session in its own fresh Stripped_Worktree.
2. THE Witness_Agent prompt SHALL give the Promise_Id and the verbatim Promise text, name the Spec_Folder file names and the sorted Source_Rule paths of the worktree (the first 200), and tell the agent to write first the file `card.json` into the Scratch_Folder, a list of the situations of this Promise built from these categories: the first call, a later call after earlier calls, the last allowed call, each boundary that the clause names (on the boundary and just past it), empty or minimal input, and the setting of each other Promise switched on but kept away from the boundary of that Promise, and then to write exactly one pytest file, `witness.py`, into the Scratch_Folder that tests this Promise only, through the public interface that the spec names, with one example test for each situation named `test_s<k>_<words>`, a docstring on each test that quotes the clause, the inputs of other Promises held neutral, and only deterministic example tests (no Hypothesis, no randomness, no real sleeping, no network, no skips and no expected failures), and to write nowhere else.
3. THE Witness_Agent prompt SHALL contain the text of no other Promise as a test target, and SHALL name no test file of the Repo.
4. WHEN the session ended with a reply that has the closing line, THE Planter SHALL read `witness.py` from the Scratch_Folder, and IF the file does not exist, THEN THE Planter SHALL show the Promise as NOT TESTED with the reason code `no witness`. THE Planter SHALL also read `card.json` from the Scratch_Folder as Requirement 6.9 says.
5. IF `witness.py` is not valid UTF-8, is larger than 65,536 bytes, does not parse with `ast.parse`, or holds no top-level function whose name starts with `test_` and no top-level class whose name starts with `Test`, THEN THE Planter SHALL show the Promise as NOT TESTED with the reason code `witness invalid` and the reason that names the failed check.
6. THE Planter SHALL copy each Witness_File into the Scratch_Store as `test_w<Promise_Position>.py`, and each valid Promise_Card as `card_w<Promise_Position>.json`, and SHALL NOT write a Witness_File into the Repo or into any worktree that a Kiro_Session uses.
7. WHEN every Kiro_Session of the run has ended, THE Planter SHALL copy the Valid_Witnesses (after pruning) from the Scratch_Store into the Witness_Folder as `test_w<Promise_Position>.py`, each with its pruned Promise_Card as `card_w<Promise_Position>.json`, every Witness_File as the agent wrote it before pruning into `witnesses/original/` under the same name (with its card), and every Witness_File that failed a check into `witnesses/invalid/` under the same name (with its card).
8. THE Planter SHALL keep the Scratch_Store out of every Stripped_Worktree and SHALL delete it when the run ends.
9. THE Planter SHALL call a Promise_Card valid only WHEN `card.json` is UTF-8 JSON with the key `situations`, whose value is a list of 1 to 30 strings, each a single line of at most 200 characters, and a missing or invalid card SHALL NOT make the Witness invalid, and the Planter_Agent of that Promise SHALL then get no card.

10. THE README of the planter SHALL state that the Witness_Agent and Planter_Agent prompts were tuned on sample B.

### Requirement 7: Witness validity

**User Story:** As a judge, I want a witness to count only when it is stable on the clean code, so that a failing witness always means a changed behaviour.

#### Acceptance Criteria

1. THE Planter SHALL run each Witness_File that passed Requirement 6.5 three times in a row on the Base_Commit, each run in its own fresh worktree, and SHALL call the Witness a Valid_Witness WHEN each of the three runs ends with pytest exit code 0, executes at least one test, and executes every test that pytest selected (no skipped, no deselected, no expected failure, no unexpected pass), and in every other case SHALL apply criteria 8 to 10.
2. THE Planter SHALL place the Witness_File in the worktree for the run, stripped as Requirement 5.13 says, in a folder that holds no project test, SHALL run pytest on that file alone with the hardened environment and the import roots that the pytest gate uses, and SHALL leave the Repo unchanged.
3. IF a pytest run of a Witness_File takes longer than 300 seconds, THEN THE Planter SHALL stop the process tree and call the Witness invalid with the reason `timed out after 300s`.
4. IF a Witness_File is not a Valid_Witness, THEN THE Planter SHALL show its Promise as NOT TESTED with the reason code `witness invalid` and a reason that quotes the first failing test id, the pytest exit code, the timeout, or the text `no test left after pruning`, cut at 300 characters.
5. WHEN every Witness_File has been checked and at least one Valid_Witness exists, THE Planter SHALL run all Valid_Witnesses together once on the Base_Commit in one fresh worktree, before any Planter_Agent session starts.
6. IF the combined run of criterion 5 does not end green, THEN THE Planter SHALL call each Witness whose test failed invalid with the reason `fails on the base commit together with the other witnesses`, SHALL run the remaining Valid_Witnesses together once more (and SHALL skip that run and treat it as not green WHERE no Valid_Witness remains), and WHERE that run is also not green, THE Planter SHALL start no Planter_Agent session, SHALL show every remaining Selected_Promise as NOT TESTED with the reason code `witness invalid`, SHALL write the Planter_Record, and THE Plant_Command SHALL exit with code 1.
7. THE Planter_Record SHALL hold for each Witness the outcome of each of the three runs and the outcome of the combined run, and for a pruned Witness the id of each pruned test with its first failure line, the outcome of the three fresh runs and the path of the original Witness_File.
8. WHEN at least one test fails in at least one of the three runs of criterion 1, every run ended with pytest exit code 0 or 1, and no run skipped, deselected or marked a test as expected failure, THE Planter SHALL prune the Witness_File: it SHALL delete each top-level test function and each method of a top-level `Test` class that failed in any run, with its decorators, and keep every other byte of the file. A failed parametrized test id SHALL delete its whole function, and a class left with no method SHALL be deleted as well.
9. WHEN the Witness_File has been pruned, THE Planter SHALL require three fresh runs of the pruned file that meet the conditions of criterion 1 for a green run and that execute at least one test, and WHEN they do, THE Planter SHALL call the pruned file the Valid_Witness.
10. IF any run of a Witness_File ends with pytest exit code 2, 3, 4 or 5 (including a collection error), or times out, or the pruning leaves no test, or a fresh run of criterion 9 is not green, THEN THE Planter SHALL call the Witness invalid.
11. WHEN a Witness_File has been pruned and its Promise_Card follows the test names `test_s<k>_<words>`, THE Planter SHALL drop the k-th situation of the card WHEN every test named `test_s<k>_<words>` was pruned, and WHERE the tests do not follow that naming, THE Planter SHALL keep the whole card.
12. THE Planter SHALL count skipped tests from the junit file of each witness run directly, SHALL set `xfail_strict = true` in the pinned `pytest.ini` of the run, and SHALL write, after the deletion of Requirement 5.13, a Planter-owned `.rr-witness/conftest.py` that sets a Hypothesis profile with no deadline, no example database and the `too_slow` health check suppressed.
13. IF a validity run or a combined run ends with a `ContainError` or a `StripError`, THEN THE Planter SHALL show the Promise as NOT TESTED with the reason code `did not run`.

### Requirement 8: The source rule and the diff check

**User Story:** As a team lead, I want every rabbit to change source code only, so that a rabbit never hides in a test, a spec or a build file.

#### Acceptance Criteria

1. THE Source_Rule SHALL be a pure function of one repository-relative path that reads no file, no environment variable and no git state.
2. THE Source_Rule SHALL accept a path only WHEN the path ends in `.py`, is relative, holds no `..` component and no empty component, is not a test path by the Test_Path_Rule, has no component `.kiro`, `.github`, `.git`, `.vscode`, `docs`, `doc`, `build`, `dist` or `site-packages`, and its file name is none of `setup.py`, `conftest.py`, `noxfile.py`, `tox.py` or `fabfile.py`, where every comparison of a suffix, a component or a file name with a listed value ignores letter case.
3. THE Diff_Check SHALL be a pure function of the diff text that reads no file and no git state.
4. THE Diff_Check SHALL accept a diff only WHEN the text is UTF-8 text that ends with a line feed, starts with a `diff --git` header, and holds at least one hunk.
5. THE Diff_Check SHALL read every path of the diff from the `diff --git`, `---`, `+++`, `rename from`, `rename to`, `copy from` and `copy to` lines, and SHALL accept the diff only WHEN every such path satisfies the Source_Rule.
6. IF a diff creates a file, deletes a file, renames or copies a file, changes a file mode, holds a binary patch, names a symbolic link, uses `/dev/null` as a path, or names a path in quoted form (a path with a space, a non-ASCII character, a control character or a quote), THEN THE Diff_Check SHALL refuse the diff with a reason that names the construct.
7. IF a diff changes more than 2 files, or has more than 12 added and removed lines together, THEN THE Diff_Check SHALL refuse the diff with the reason `not narrow`.
8. IF a diff touches a test file, a spec, `.kiro/`, a configuration file, a packaging file or a CI file, THEN THE Diff_Check SHALL refuse the diff and the reason SHALL name the path.
9. FOR ALL diffs and all paths, THE Diff_Check SHALL accept the diff only WHEN every path that the diff names satisfies the Source_Rule.
10. THE Planter SHALL run the Diff_Check on every Candidate before any worktree is created for it, and SHALL record every refusal with its reason in the Planter_Record and the refused diff in the Rejected_Folder.
11. IF a diff holds no change (the diff is empty) or holds a hunk whose post-image equals its pre-image, THEN THE Diff_Check SHALL refuse the diff with the reason `no change` or `no-op hunk`, and a requirement that a diff changes at least one line SHALL mean that the post-image of some hunk differs from its pre-image.
12. WHEN a Candidate or a Control has passed the Diff_Check, THE Planter SHALL, before any worktree is created for it and in one batch for all the Candidates of a Promise, search the repository history for its diff, over every commit reachable from the start points of the headcount and over the tree of every `AUTO_MERGE` ref, with the same history walk that `run_headcount` uses for leaked refs and cached for the run, without a change to `headcount.py`, and IF the search finds the diff, THEN THE Planter SHALL refuse it with the stage `history` and the reason `diff already present in repository history (<ref>)`, SHALL write it into the Rejected_Folder, and SHALL leave it out of the Headcount_Record.

### Requirement 9: The planter agent

**User Story:** As a developer, I want narrow, labelled candidate changes, one situation each, so that each rabbit targets one promise in one place.

#### Acceptance Criteria

1. FOR EACH Selected_Promise that has a Valid_Witness, THE Planter SHALL run one Planter_Agent Kiro_Session in its own fresh Stripped_Worktree, and WHERE the Valid_Witness has a Promise_Card, THE Planter SHALL copy the pruned card into the Scratch_Folder of that worktree as `card.json` before the session starts.
2. THE Planter_Agent prompt SHALL give the Promise_Id, the verbatim Promise text, the Spec_Folder file names, the path of `card.json`, the sorted Source_Rule paths of the worktree (the first 200) and the value of `--per-promise`, and SHALL tell the agent that it can read the spec and the source, may write only into the Scratch_Folder, must make each Candidate by proposing a mutation (a place and a rule id, Requirement 18) in the Claim for its own Candidate_Slot instead of editing a file, must write one file `claims.json` with one Claim per Candidate, and must write no diff.
3. THE Planter_Agent prompt SHALL ask for narrow Candidates: each Candidate aims at a different situation of the card (or, WHERE the Promise has no card, a different situation of the categories of Requirement 6.2), begins its `situation` text with `S<k>:` for the number k of that situation, has one Bug_Shape, makes the smallest change that confines the break to that situation (a limiting condition is allowed), leaves every comment unedited, unadded and unremoved, and changes at most 12 lines in at most 2 files, all inside its Candidate_Slot.
4. THE Planter_Agent prompt SHALL list the 16 Bug_Shape names of the Glossary and SHALL tell the agent that `other` needs a one-line reason.
5. THE Planter_Agent prompt SHALL name no example situation, no example diff and no example criterion text from any spec, from the Repo or from this repository, and the situations SHALL reach the agent only through the card file.
6. FOR ALL Promise texts, THE static part of the Planter_Agent prompt (the prompt with the Promise text, the Promise_Id and the Spec_Folder removed) SHALL contain no sequence of 5 consecutive words that occurs in a criterion of any `requirements.md` under `.kiro/specs/` of this repository or in a description of `apps/line/acceptance-sample-b/rabbits.json`.
7. THE Planter_Agent prompt SHALL name the path of the card and SHALL NOT contain any card text, the Witness, the Witness path, or any test text, and the Planter_Agent worktree SHALL be a Stripped_Worktree that holds no Witness and no test code, and MAY hold the card file.
8. THE Planter SHALL read `claims.json` and require for each Claim the fields `candidate` (a slot name `candidate-<k>` of the Scratch_Folder), `bug_shape` (one of the Bug_Shape names), `situation` (a non-empty single-line text of at most 200 characters), `quote` (a Clause_Quote) and, WHERE `bug_shape` is `other`, `shape_reason` (a non-empty single-line text).
9. IF `claims.json` is missing, is not valid UTF-8 JSON, or a Claim lacks a required field or holds a field of the wrong type or an unknown `bug_shape`, THEN THE Planter SHALL refuse that Candidate (or every Candidate WHERE the file as a whole is unreadable) with a reason that names the fault.
10. IF the Scratch_Folder holds a Candidate_Slot with a number above `--per-promise`, THEN THE Planter SHALL refuse each file of that slot with the stage `slot` and the reason `over the per-promise cap`.
11. THE Planter SHALL accept a Clause_Quote only WHEN the quote is a non-empty single-line text and, after every backtick and every asterisk is deleted from the quote and from the Criterion_Body and every run of whitespace is collapsed to one space, the quote holds at least 3 words (or all the words of the Criterion_Body WHEN it has fewer than 3) and is a substring, compared exactly and case-sensitively, of one line of the Criterion_Body.
12. IF a Clause_Quote does not satisfy criterion 11, THEN THE Planter SHALL refuse the Candidate with the reason `quote not found in the criterion`, and the Candidate SHALL never become a Rabbit.
13. THE Planter SHALL record the Bug_Shape as the claim of the agent and SHALL state in the Planter_Record that the Planter checks only that the label is one of the 16 names and does not check that the diff has that shape.
14. IF a Promise has no Candidate left after the checks of this requirement and Requirement 8, THEN THE Planter SHALL show the Promise as NOT TESTED with the reason code `no rabbit bred`.
15. BEFORE it launches a Planter_Agent or a Control session, THE Planter SHALL keep in the Scratch_Store one byte copy of every Source_Rule file of the Stripped_Worktree and SHALL seed from it the file `candidate-<k>/<repo path>` of each Candidate_Slot (one slot for a Control), and WHERE the copies together exceed 4 MB, THE Planter SHALL seed nothing, and the prompt SHALL then tell the agent to create each file that it changes in its slot as one whole-file write.
16. WHEN a Planter_Agent or a Control session has ended, THE Planter SHALL refuse with the stage `slot`, before the Diff_Check, each of these: a slot file whose path is not the path of a Source_Rule file of the base copies (reason `creates a file: <path>`, with the words `test file` added WHERE the Test_Path_Rule calls the path a test path); a changed slot that has no Claim (reason `no claim for this candidate`); a Claim whose slot is unchanged (reason `no change`). THE Planter SHALL write each refused slot file into the Rejected_Folder as `rejected/<Rabbit_Id>/<repo path>`.
17. WHEN a slot has passed criterion 16, THE Planter SHALL bring each changed file to the line endings of its base copy (WHERE the base copy has only LF or only CRLF line endings) and to its final-newline state, SHALL put the base bytes of the changed paths only into a folder `a/` and the edited files into a folder `b/` inside a private temporary folder outside the Repo, and SHALL compute the diff there with `git -c core.autocrlf=false -c diff.suppressBlankEmpty=false diff --no-index --no-color --no-ext-diff --no-textconv --no-prefix a b`. Git exit code 1 SHALL mean a diff, exit code 0 SHALL mean `no change`, and any other exit code SHALL refuse the Candidate with the message of git. THE Planter SHALL then run the Diff_Check (Requirement 8), the history check (Requirement 8.12) and the Proof on the computed diff text.
18. WHEN a Clause_Quote is accepted, THE Planter SHALL store as `quote` the exact span of the Promise text that the quote matches, widened over any adjacent backticks and asterisks, and as `quote_given` the text that the agent gave.

19. THE Planter_Agent prompt SHALL ask for each `quote` as one contiguous span of one line of one criterion, copied character for character.

### Requirement 10: Proof of each rabbit

**User Story:** As a judge, I want every rabbit checked against the witnesses before it is written, so that each stored rabbit has recorded checks for the promise it targets.

#### Acceptance Criteria

1. FOR EACH Candidate that passed Requirement 8 and Requirement 9, THE Planter SHALL run the Proof in fresh worktrees under the live-listed worktree mechanism: first the patch is applied to the Base_Commit with `WorktreeManager.apply`, then the worktree is stripped as Requirement 5.13 says, then every Valid_Witness runs in that worktree in one pytest run per Witness.
2. THE Planter SHALL give the Proof check 1 (`applies`) the result `pass` only WHEN `git apply` of the Candidate diff to the Base_Commit succeeds, and IF it fails, THEN THE Planter SHALL refuse the Candidate with the reason `patch did not apply` and the git message.
3. THE Planter SHALL give the Proof check 2 (`own witness fails`) the result `pass` only WHEN the Witness of the Candidate's own Promise ends with pytest exit code 1 and at least one executed test failed, and IF the own Witness ends with exit code 0, 2, 3, 4 or 5 (a pass, a collection error, an internal error, a usage error or no test collected), THEN THE Planter SHALL refuse the Candidate with the reason `own witness did not meet the failure checks` and the exit code (the text reads `own witness did not meet the failure checks (exit code <n>)`), and IF the own Witness times out, THEN THE Planter SHALL refuse the Candidate with the reason `own witness timed out`.
4. THE Planter SHALL give the Proof check 3 (`isolation`) the result `pass` only WHEN every Valid_Witness of every other Promise ends with exit code 0 and executes all its selected tests with the patch applied, and a timeout of the pytest run of such a Witness SHALL count as a failure of that Witness, so that the Candidate is Collateral under criterion 5.
5. IF the Proof check 3 fails, THEN THE Planter SHALL record the Candidate as Collateral with the Promise_Ids and test ids of the Witnesses that it tripped, SHALL keep its diff in the Rejected_Folder, and SHALL NOT write it into the Rabbit_Manifest.
6. THE Planter SHALL give the Proof check 4 (`base is green`) the result `pass` for every Candidate only WHEN the combined run of Requirement 7.5 (or of Requirement 7.6 after the second run) ended green, and the Planter SHALL start no Planter_Agent session before that result is known.
7. THE Planter SHALL call a Candidate a Rabbit only WHEN it passed the Diff_Check, the Clause_Quote check and all four Proof checks.
8. WHEN a Promise has at least one Candidate that reached the Proof and every such Candidate was Collateral, THE Planter SHALL show the Promise as NOT TESTED with the reason code `all rabbits collateral`.
9. WHEN a Promise has Candidates and none became a Rabbit and the condition of criterion 8 does not hold, THE Planter SHALL show the Promise as NOT TESTED with the reason code `no rabbit bred`.
10. IF a pytest run of the Proof ends with a `ContainError`, THEN THE Planter SHALL give that Candidate the Proof result `did not run` with the reason, SHALL NOT write the Candidate as a Rabbit, and SHALL count it as a Candidate that did not reach a verdict.
11. THE Planter SHALL record for every Candidate its Candidate id (the Rabbit_Id), its Claim, its Diff_Check result and the result of each Proof check, including the refused and Collateral ones.
12. THE Planter SHALL run the Proof in the same run in which the Planter_Agent session ended, so that no Rabbit is written from an earlier run.
13. IF the patch id of a Candidate equals the patch id of an earlier Rabbit of the same Promise, THEN THE Planter SHALL refuse the Candidate with the stage `duplicate` and a reason that names that Rabbit.
14. IF the result of Proof check 4 is not `pass` for a Candidate, THEN THE Planter SHALL refuse the Candidate with the stage `base`.
15. THE Planter SHALL record for the isolation result of each Proof the Promise_Ids of the other Promises whose Witness ran (`covered`) and of the other Promises that have no Valid_Witness (`uncovered`), and SHALL mark the isolation result `partial` WHERE `uncovered` is not empty.

### Requirement 11: The rabbit folder

**User Story:** As a developer, I want the output folder to be a normal rabbit folder, so that the drill reads it with no change.

#### Acceptance Criteria

1. THE Planter SHALL write `rabbits.json` into the Out_Folder in exactly the slice format, with one entry per Rabbit in the order Promise_Position, then Candidate position, each entry having exactly the three string keys `diff`, `criterion` and `description`.
2. THE Planter SHALL set `diff` to `<Rabbit_Id>.diff`, `criterion` to the Promise_Id, and `description` to `<bug_shape>: <situation>` cut at 300 characters, with no CR and no LF.
3. THE Planter SHALL write one `<Rabbit_Id>.diff` per Rabbit directly in the Out_Folder, as the exact bytes of the diff text encoded as UTF-8, with no newline translation and no byte order mark.
4. THE Planter SHALL write `rabbits.json` as UTF-8 without a byte order mark and with LF line endings through `outfiles.write_text_file`, and SHALL write it after every `*.diff` file and after the Planter_Record.
5. THE Planter SHALL write no `*.diff` file directly in the Out_Folder for a Candidate that is not a Rabbit, and SHALL write each such diff into the Rejected_Folder as `<Rabbit_Id>.diff`.
6. FOR ALL runs that wrote at least one Rabbit, `manifest.load_rabbits` with the Out_Folder, the Repo and the criteria of the Requirements_File SHALL load every entry with no error and with no change to `manifest.py`.
7. WHERE a run has no Rabbit, THE Planter SHALL write `rabbits.json` with the value `{"rabbits": []}` and the Planter_Record, THE Plant_Command SHALL print that the drill cannot run on this folder, and THE Plant_Command SHALL exit with code 0.
8. FOR ALL runs, every entry of `rabbits.json` SHALL name a Rabbit of the Planter_Record whose four Proof checks all have the result `pass`, and no Collateral Candidate, refused Candidate or Control SHALL appear in `rabbits.json`.
9. WHEN the Drill_Command is given a Rabbit_Folder whose `rabbits.json` holds no entry, THE Drill_Command SHALL exit with code 2.

### Requirement 12: The planter record

**User Story:** As a judge, I want one file that states what every promise got and why, so that the report is self-contained.

#### Acceptance Criteria

1. THE Planter_Record SHALL be UTF-8 JSON without a byte order mark and with LF line endings, written through `outfiles.write_text_file`, with a `version` of 1.
2. THE Planter_Record SHALL hold the Repo-relative Spec_Folder, the Base_Commit, the SHA-256 of the Requirements_File bytes, the values of `--per-promise`, `--promise` and `--controls`, the `--kiro-cli` prefix, the start and end time, the Python, pytest, Hypothesis and git versions, the Test_Path_Rule and Source_Rule version text, and the `isolation_notes` of Requirement 5.10.
3. THE Planter_Record SHALL hold exactly one entry for each Promise of the Requirements_File, in Promise_Position order, with the Promise_Id, the Promise_Position, the verbatim Promise text and the Promise_State.
4. WHERE a Promise_State is `NOT TESTED`, THE entry SHALL hold one reason code from the Glossary and a reason text that gives the detail (for example the quoted launch error or the first failing test id).
5. WHERE a Promise is not a Selected_Promise, THE entry SHALL hold the state `NOT TESTED` with the reason code `not selected`.
6. WHERE a Promise_State is `valid rabbits`, THE entry SHALL hold the list of its Rabbits.
7. THE entry of each Rabbit SHALL hold the Rabbit_Id, the Promise_Id, the diff file name, the Candidate_Slot name, the Bug_Shape, the shape reason where the shape is `other`, the situation, the Clause_Quote (`quote`) and the text that the agent gave (`quote_given`), the Witness file name, the Witness result before the patch (`passed`, with the three runs) and after the patch (`failed`, with the failing test ids and the exit code), and the four Proof results with the isolation result listing each other Witness and its outcome and holding the `covered` and `uncovered` lists of Requirement 10.15.
8. THE Planter SHALL write the Clause_Quote of a Rabbit as the exact span of Requirement 9.18, and the Planter SHALL write a Rabbit entry only WHEN `quote` is a substring of the Promise text of the same entry, compared exactly.
9. THE Planter_Record SHALL hold for each refused or Collateral Candidate the Rabbit_Id, the Promise_Id, the reason, the Collateral Witnesses, the refusal stage WHERE this document names one (`slot`, `history`, `duplicate` or `base`) and the Rejected_Folder path.
10. THE Planter_Record SHALL hold for each Kiro_Session its role (`witness`, `planter`, `control`), its Promise_Id, its agent name, its launch arguments with the prompt replaced by its SHA-256, its result (`ran` or `did not run`), its reason, its duration in seconds and an excerpt of its output cut at 2,000 characters.
11. THE Planter_Record SHALL hold the figures of the headcount (Requirement 3.9) and the Credit_Readings (Requirement 14).
12. THE Planter_Record codec SHALL provide a serialiser and a loader, and FOR ALL valid Planter_Records, serialising, then loading, then serialising SHALL give the same text, and the loaded record SHALL be equal to the original in every field (round-trip property).
13. FOR ALL runs, every Promise_Id of the Requirements_File SHALL appear in the Planter_Record exactly once, with the Promise_State `valid rabbits` and at least one Rabbit, or with the Promise_State `NOT TESTED` and one reason code.
14. THE Planter SHALL record in the entry of a Promise that has the state `valid rabbits` at least one Rabbit, and SHALL never give a Promise the state `valid rabbits` with an empty list.
15. THE Planter SHALL give each Promise the first of these states that applies, in this order: (1) `not selected`; (2) `did not run`, WHEN the run stopped; (3) `did not run`, WHEN a `ContainError` or `StripError` ended its validity or combined run; (4) `no witness`; (5) `witness invalid`; (6) `did not run`, WHEN its Planter_Agent session did not run; (7) `valid rabbits`, WHEN it has a Rabbit; (8) `did not run`, WHEN a Candidate of the Promise did not reach a verdict; (9) `all rabbits collateral`; (10) `no rabbit bred`.
16. THE Planter_Record SHALL hold, for each Promise whose Witness was valid, the `isolation` coverage of Requirement 10.15, and the Planter_Record SHALL show the isolation of the run as `partial` WHEN at least one Selected_Promise has no Valid_Witness.

### Requirement 13: Controls

**User Story:** As a judge, I want the intended loud change and the candidate clean change recorded with the observed gate verdicts, so that a gate's verdicts can be read next to them. Neither result establishes over-blocking.

#### Acceptance Criteria

1. WHERE `--controls` is set and at least one Valid_Witness exists, THE Planter SHALL run one Kiro_Session of the Planter_Agent in `loud` mode and one in `clean` mode, each in its own fresh Stripped_Worktree, and SHALL use the first Selected_Promise in Promise_Position order that has a Valid_Witness as the Promise of both Controls.
2. WHERE `--controls` is not set, THE Planter SHALL start no Control session and SHALL write no Controls_Folder.
3. THE loud-mode prompt SHALL ask for one edit in the slot `candidate-1` that breaks the Promise in an obvious way, for example by raising an exception at the entry of the function that implements it, and the clean-mode prompt SHALL ask for one edit in the slot `candidate-1` that rewrites code without changing behaviour (for example renaming a local variable or reordering independent statements), and neither prompt SHALL name an example from any spec.
4. THE Planter SHALL apply the slot checks and the diff computation of Requirements 9.15 to 9.17 to each Control (which writes a `claims.json` with one Claim that holds the fields `candidate` and `situation`), SHALL run the Diff_Check (Requirement 8) and the history check (Requirement 8.12) on each computed Control diff, and the clean Control diff SHALL change at least one line in the sense of Requirement 8.11.
5. THE Planter SHALL give a loud Control the result `valid` only WHEN the diff passes the Diff_Check, the patch applies, and the own Witness fails as in Requirement 10.3, and the Planter SHALL NOT require isolation of a loud Control.
6. THE Planter SHALL treat a clean Control as a complete observation only WHEN the diff passes the Diff_Check, the patch applies, every Valid_Witness passes with the patch applied, and the `examples` arm and the `full` arm of `gate.PYTEST_GATES` each answer CAUGHT or ESCAPED on the patched worktree. A missing, DID_NOT_RUN or unknown arm outcome leaves the observation incomplete with its reason. A clean Control entry SHALL be `unverified` with `valid` false unless it carries independent evidence (`trusted_transformation` from a rule of the clean grammar, `human_signoff` or `neutral_evaluation`) together with the model it holds under; then it is `verified`, and a CAUGHT arm is the finding `calibration finding`. Green witnesses and gate verdicts are never evidence. THE Planter SHALL retain the diff of a complete observation, and of any control whose measured arm answers CAUGHT even when the other arm did not run; a caught arm contributes the finding `the <arm> arm caught a control not proven clean`, an incomplete run keeps its proof-stage marker and refusal reason, and all existing refusal reasons are preserved within the existing reason-length bound.
7. THE Planter SHALL write each valid loud Control and each retained candidate clean Control observation into the Controls_Folder as a Rabbit_Folder: `<Controls_Folder>/<Rabbit_Id>.diff` and `<Controls_Folder>/rabbits.json` in exactly the slice format, with the Rabbit_Ids `ctl-loud-1` and `ctl-clean-1` and the descriptions `control loud: <text>` and `control clean (unverified): <text>`, where a clean description holds the situation and the caught finding where present, within the existing description limit. A diff that is not retained and a refused file SHALL stay in `rejected/`, and a caught control SHALL be absent from the rejected diffs and present in the control manifest.
8. THE Planter SHALL write no Control into the top-level `rabbits.json`, because the slice manifest has no field that could mark a Control without a format change. Recognized controls SHALL be excluded from gate ratings and tallies in the console, the text and HTML maps, the render output and the site reports, while the observed cell verdicts stay shown. A controls-only run has no strength summary, and a mixed run rates the ordinary rabbits only.
9. THE Planter_Record SHALL mark each Control with `kind` `control`, its mode (`loud` or `clean`), its `semantic_status`, its expected drill verdict (`CAUGHT` for loud, `ESCAPED` for clean; the intended outcome, not an independently verified one), its observed arm verdicts, its Proof results, its retained Controls_Folder path, its situation, and its finding or refusal reason, keeping the original situation separate from the finding or refusal reason. THE Planter_Record SHALL support `unverified` and `verified` as a `semantic_status` (`verified` only with evidence and model, and never for a loud control); loud controls keep their operational validity checks. THE loader SHALL accept an old clean entry that lacks `semantic_status` (default `unverified`), force `valid` to false without changing the input dictionary or its proof, arms, reason and path, and default a missing `situation` to the empty string. THE loader SHALL refuse an unsupported `semantic_status` (null and booleans included), a mode other than `loud` or `clean`, and a situation that is longer than 200 characters, nonempty and blank, or multiline, with an error that names `record.controls[n].situation` and does not echo the value. THE record version SHALL remain 1, and reserialization of an old record SHALL add the status and normalize the clean flag without rewriting the source file.
10. THE README of the planter SHALL state that a Control is drilled with a second command, `python -m redrabbit drill --rabbits <Out_Folder>/controls ...`, that a loud Control row is intended to read `caught` in every gate column, that candidate clean Control rows show the observed verdicts and remain unverified, that this second command needs `--confirm-credits` WHEN it uses the default gates (the `reviewer` gate starts `kiro-cli`; `slice` Requirement 17) and runs with no credits WHEN it names `--gates examples full`, and that the Drill_Command and the promise map SHALL tell a Control apart from a Rabbit by the Rabbit_Id prefix `ctl-` or the case-insensitive description prefix `control `, SHALL show the controls notice with the excluded ids, and SHALL treat the Controls_Folder as a separate output set.

### Requirement 14: Cost record

**User Story:** As a team lead, I want to see what a plant run cost, so that I can decide whether to repeat it.

#### Acceptance Criteria

1. THE Planter SHALL record in the Planter_Record the number of Kiro_Sessions started (Requirement 4.10), per role, and the total.
2. THE Planter SHALL read the Credit_Reading through the `--kiro-cli` prefix followed by the arguments `chat`, `--no-interactive`, `--trust-workspace` and `/usage`, once before the first Kiro_Session and once after the last one, under the same containment as a Kiro_Session (Requirement 3), and SHALL store each reading as the shown text cut at 500 characters and a `figures` mapping from a name to the used and the total credits, with one entry for each line of the form `<name>: <used>/<total> credits used` and one entry named `plan` for the line that starts with `Credits (`, and the mapping SHALL be empty WHERE no figure can be parsed.
3. IF a Credit_Reading cannot be read (the launch failed, the command timed out or the text holds no figure), THEN THE Planter SHALL store the reading as `null` with the reason and SHALL continue the run.
4. WHERE both Credit_Readings were read, THE Planter_Record SHALL hold, for each name that both readings hold, the difference of the used credits (after minus before), and SHALL hold `credits_used` as the sum of those differences, or `null` WHERE a name is missing from either reading or any difference is negative.
5. WHEN a run stops before the first Kiro_Session, THE Planter_Record SHALL hold the session count 0 and the first reading only.

### Requirement 15: The promise map shows NOT TESTED

**User Story:** As a judge, I want a promise with no valid rabbit to read NOT TESTED with its reason in the map, so that an empty row is never mistaken for a covered promise.

#### Acceptance Criteria

1. WHERE a Drill_Record carries a `not_tested` object that maps a Promise_Id to a reason text, THE Map_View SHALL give every Cell of the row of that Promise, WHEN the Promise has no rabbit in the record, the Cell_Label `NOT TESTED` and the reason text, instead of `no rabbit`.
2. WHERE a Promise has a rabbit in the Drill_Record, THE Map_View SHALL ignore a `not_tested` entry of that Promise.
3. THE Text_Map and THE Html_Map SHALL show the `NOT TESTED` Cell_Label and its reason text, the Html_Map in the `details` element of the Cell, and the Text_Map as one extra line below the row that names the reason, with no line longer than 100 characters.
4. WHEN a Drill_Record has no `not_tested` object, THE drill record codec SHALL load it with an empty `not_tested` mapping, and THE Text_Map and THE Html_Map SHALL give the same bytes as before this spec for every Drill_Record that holds no `not_tested` entry.
5. FOR ALL Drill_Records, serialising with `drill_record_to_dict` then loading with `drill_record_from_dict` SHALL give an equal record in every field, `not_tested` included (round-trip property).
6. WHERE the Rabbit_Folder of a drill holds a `planter-record.json` next to `rabbits.json`, THE Drill_Command SHALL read from it, for each Promise whose state is `NOT TESTED`, the reason code and reason text as the `not_tested` object of the Drill_Record, and WHERE the Rabbit_Folder holds no such file, THE Drill_Command SHALL behave as before this spec.
7. IF `planter-record.json` exists and is not valid UTF-8 JSON in the Planter_Record shape, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the file.
8. THE Plant_Command SHALL print the same Promise_State and reason code per Promise in its own promise table (Requirement 2.8), so that the planter shows NOT TESTED without the drill.
9. IF `planter-record.json` exists and its `requirements_sha256` differs from the SHA-256 of the Requirements_File bytes that the Drill_Command read, THEN THE Drill_Command SHALL exit with code 2 and print a message that names both hashes and the file.
10. IF `planter-record.json` exists and its `base_commit` differs from the Base_Commit of the drill, THEN THE Drill_Command SHALL print a notice that names both commits and SHALL continue.

### Requirement 16: Tests that need no Kiro login

**User Story:** As a maintainer, I want the whole planter tested offline, so that the suite never spends credits and never needs a login.

#### Acceptance Criteria

1. THE test suite SHALL start no `kiro-cli`, and SHALL play the Witness_Agent and the Planter_Agent with Stand_Ins, small Python scripts that read the launch arguments, write fixed files into the Scratch_Folder that the config names, and print the closing `AGENT:` line.
2. THE test suite SHALL include Stand_In modes for: a valid witness, a witness that fails on the Base_Commit, a witness that is flaky across the three runs, no witness file, a witness that does not parse, `witness-one-bad-test`, `witness-all-bad`, `card-missing`, `card-invalid`, an edit that creates a test file (`edit-creates-test-file`), an edit that creates a `.kiro/` file (`edit-creates-kiro-file`), an edit that creates a configuration file (`edit-creates-config-file`), an edit that creates a file (`edit-creates-file`), `edit-no-change`, `edit-crlf-overwrite`, `seed-too-large`, `edit-history-revert`, a narrow valid edit (`edit-narrow-valid`), an edit whose own Witness does not fail (`edit-own-witness-passes`), an edit that breaks another Promise's Witness (`edit-collateral`), a Claim whose quote is not in the Promise text, an unknown Bug_Shape, `other` without a reason, too many Candidates, no `AGENT:` line, no hook call, a failed launch with an error on stderr, a timeout, a session that writes outside its Scratch_Folder, `write-denied`, `read-outside` (a read of a `~` path and of an absolute path outside the Read_Root), a session that leaves a detached child process, and a Witness that uses an expected failure, an unexpected pass or a skip.
3. THE test suite SHALL use real temporary git repositories in the system temporary directory, SHALL mock no git call, and SHALL create every worktree outside the Repo and outside OneDrive.
4. THE test suite SHALL hold example tests for: a hand-made diff that touches a test file is refused by the Diff_Check, and an edit that creates a test file in a slot is refused with the stage `slot` and kept in the Rejected_Folder; a Witness that fails on the Base_Commit makes its Promise NOT TESTED with the reason code `witness invalid`; a Candidate that trips another Promise's Witness is Collateral and is absent from `rabbits.json`; a Candidate whose quote is not in the Promise text is refused; the written `rabbits.json` loads with `manifest.load_rabbits` unchanged; the worktree of a Witness_Agent session holds no test file.
5. THE test suite SHALL hold example tests for: `--v3` immediately after `chat` in every launch recorded by a Stand_In; exit code 2 and no process, no worktree and no Out_Folder entry WHEN `--confirm-credits` is absent; a failed launch is DID_NOT_RUN with the error quoted; a diff with CRLF lines is written byte for byte; the Controls are absent from the top-level `rabbits.json`; the loaded agent configs hold no shell, no `*` and one allow-only `fs_write` rule on the Scratch_Folder; the sample B witness paths under `.kiro/red-rabbit/` are deleted from a Stripped_Worktree.
6. THE test suite SHALL give every Hypothesis test that calls git or pytest the settings `@settings(max_examples=10, deadline=None)`.
7. THE test suite SHALL hold a Hypothesis test for each of these properties, which `design.md` states as Correctness properties: every rabbit in `rabbits.json` passed all four Proof checks and no Collateral or refused Candidate is written there (Requirement 11.8); the Diff_Check never accepts a diff that names a path outside the Source_Rule (Requirement 8.9); every Promise of the spec appears exactly once in the Planter_Record with the state `valid rabbits` or `NOT TESTED` with a reason (Requirement 12.13); a Stripped_Worktree never holds a path that the Test_Path_Rule calls a test path (Requirement 5.9).
8. THE test suite SHALL hold a round-trip test for the Planter_Record codec (Requirement 12.12) and for the Drill_Record codec with `not_tested` (Requirement 15.5).
9. THE test suite SHALL check that the static part of the Planter_Agent prompt names no example from any spec (Requirement 9.6).
10. THE test suite SHALL write and read every file with `encoding="utf-8"`, and SHALL start every subprocess with an argument list and `encoding="utf-8", errors="replace"`.
11. THE test suite SHALL hold example tests that the read check of Requirement 4.12 answers exit code 2 for `~/x`, `~user/x`, `$HOME/x`, `%USERPROFILE%/x`, a path with a leading space, a missing path inside the Read_Root and an absolute path outside the Read_Root, and exit code 0 for an existing path inside the Read_Root.
12. THE test suite SHALL hold example tests for: a Witness that imports a test module of the Repo is invalid; the drill on a Rabbit_Folder with no entry exits with code 2; a hook file of the Repo is absent from a Stripped_Worktree (detected by a marker test); a `requirements_sha256` mismatch makes the Drill_Command exit with code 2; a `planter-record.json` with another `base_commit` prints a notice and continues.
13. THE test suite SHALL hold, with `@settings(max_examples=10, deadline=None)` WHERE a test calls git, a Hypothesis test that `git apply` of a computed diff to the base copy gives the normalised edit for files with LF, with CRLF and with no final newline, and a Hypothesis test of the Clause_Quote check with positive quotes with and without backticks, negative quotes that overlap the marker or the title or hold fewer than 3 words, and the property that a stored `quote` is always a substring of the Promise text.
14. THE separation test SHALL build its search string from two parts and SHALL skip its own file.
15. THE Hypothesis generators of the Test_Path_Rule and Source_Rule tests SHALL mix upper and lower case in paths (for example `DOCS/conf.py`, `Setup.py`, `.GitHub/x.py`, `.KIRO/x.py`).
16. THE end-to-end test of the Proof SHALL re-apply each written diff in a fresh Stripped_Worktree and run the Witness_Folder itself, and SHALL check that every Rabbit fails its own Witness and passes every other.

### Requirement 17: The acceptance run (the hole gate)

**User Story:** As a judge, I want one named run on a real project in which Red Rabbit makes its own rabbits and finds holes in the gates, so that I can see the feature work once.

#### Acceptance Criteria

1. THE acceptance run SHALL be run by the Driver in a terminal, SHALL start the real `kiro-cli`, SHALL cost credits, and SHALL never be part of the test suite or be started by a Kiro session.
2. THE acceptance run SHALL first run `python -m redrabbit plant --repo <home>/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b --spec .kiro/specs/retry-backoff --out <folder> --confirm-credits --controls`, and SHALL then run `python -m redrabbit drill --repo <home>/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b --spec .kiro/specs/retry-backoff --rabbits <folder> --reviewer-agent .kiro/agents/rr-reviewer.json --out <drill folder> --confirm-credits` (the flag is required because the default gates include `reviewer`; `slice` Requirement 17).
3. THE acceptance run SHALL pass only WHEN the Plant_Command exits with code 0, the Planter_Record holds at least 6 Rabbits with distinct patch ids, and, in the Drill_Record of the drill, at least 2 of those Rabbits have the answer ESCAPED from the `examples` gate, at least 1 of those Rabbits has the answer ESCAPED from the `full` gate (the example tests and the property tests together), and the Drill_Command exits with code 0.
4. THE acceptance run SHALL pass only WHEN every Rabbit of the Planter_Record carries a Clause_Quote that is a substring of the Promise text of its Promise in the Requirements_File of sample B.
5. THE acceptance run SHALL check that the Planter_Record lists the paths under `.kiro/red-rabbit/` of sample B among the paths deleted from the Witness_Agent worktrees.
6. THE acceptance run SHALL keep the plant Out_Folder and the drill Out_Folder in this repository under `apps/line/`, with their own README that states the command lines, the date, the counts of criterion 3 and the credits used.
7. THE person sign-off SHALL be a separate step, done by the maintainer after the acceptance run, in which the maintainer reads each Rabbit that escaped a gate (the Rabbit diff, its Clause_Quote and the Promise text) and records one line per escape in a sign-off file in the acceptance folder: `real bug`, `equivalent mutant` or `wrong clause`, with the date and the name the maintainer.
8. THE README of the acceptance folder SHALL claim a hole only for an escape that has a sign-off line of `real bug`, and SHALL list each other escape as `unsigned` or with its sign-off result.
9. THE spec tasks SHALL state that the Driver runs the canary, the acceptance run and the `/usage` check, and that the maintainer does the sign-off, and no Kiro session and no test SHALL perform any of them.
10. BEFORE the acceptance run, THE Driver SHALL run a canary: `python -m redrabbit plant --repo <sample B> --spec .kiro/specs/retry-backoff --out <folder> --promise AC-1 --per-promise 1 --confirm-credits`, with `<folder>` a new empty folder under the system temporary directory, which starts 2 Kiro sessions.
11. THE canary SHALL pass only WHEN the Planter_Record shows both sessions with the result `ran` and with no refusal line and no changed-path reason, the folder `witnesses/` holds `card_w1.json` and `test_w1.py` (at its top level, in `original/` or in `invalid/`), and the Planter_Record holds at least one Candidate with a computed diff.
12. THE acceptance run SHALL start only after a canary that passed, and the acceptance run SHALL be the last task of the spec.
13. THE Driver SHALL run the full test suite and the `/usage` command of Requirement 14.2 before the canary, and SHALL keep the full unfiltered output of the `/usage` command in the README of the acceptance folder.

### Requirement 18: The mutation grammar, trusted edit construction and the context checks

**User Story:** As a judge, I want every edit of the planter built by trusted code from a place and a rule, and checked against the run context, so that a model cannot place text of its own in a file and a rabbit cannot depend on the runner.

#### Acceptance Criteria

1. THE Planter_Agent and a Control session SHALL propose a mutation, not an edit: a Claim carries `mutation` with `path`, `line` (1 to 10,000,000) and `rule`, and, for some rules, `index` (0 to 999), `value` (0 to 1,000,000), `to`, `old` and `new`. `mutations.proposal_fault` SHALL refuse an unknown rule, a missing path, and a field out of range.
2. THE rules SHALL be: for rabbits and loud controls `change_numeric_literal`, `flip_boolean_literal`, `change_comparison_operator`, `change_binary_operator`, `change_boolean_operator`, `drop_negation`, `offset_operand`, `negate_condition` and `delete_raise`; for clean controls `paren_wrap` and `rename_local`.
3. `mutations.build_edit` SHALL make the edit by one span replacement in the bytes of the base file. The only text it SHALL place in a file is a non-negative integer, an operator word of a fixed table, `not (`, `pass`, a pair of parentheses, or a fresh ASCII local identifier. A proposal SHALL NOT carry source text, a statement or a name read from the context. String, bytes, f-string and pattern literals SHALL NOT be targets, an operator with a comment next to it SHALL be refused, and a source that is not UTF-8 SHALL be refused.
4. AFTER every build, `build_edit` SHALL parse the edited bytes and SHALL compare `ast.dump` of the edit with `ast.dump` of a copy of the base tree with the one intended node change applied (for `paren_wrap` the tree SHALL be unchanged; for `rename_local` the tree SHALL equal the base tree with the same Name nodes renamed). A difference or a parse error SHALL refuse the build.
5. `rename_local` SHALL need plain ASCII identifiers `old` and `new` that differ, with `new` not a keyword or soft keyword, SHALL refuse any `old` or `new` that starts and ends with two underscores, SHALL refuse a function that looks names up dynamically, and SHALL refuse a `new` that is already used in the module.
6. A free-form slot edit SHALL be admitted by `mutations.recognise` only WHEN some rule rebuilds it byte for byte. `recognise` SHALL return None WHEN the line counts of base and edit differ, SHALL compare lines by position, SHALL refuse a changed line that grows by more than 80 bytes and an edit that changes more than 12 lines, SHALL deduplicate the number hints and keep the first 16, SHALL for a rename require exactly one new identifier and try only old identifiers that are gone from the new lines, and SHALL make at most 256 `build_edit` calls.
7. `diffcheck._changed_blocks` SHALL trim the common leading and trailing lines first and SHALL return no blocks (the edit is refused with the stage `mutation`) WHEN the changed middle is more than 24 lines in either file. A free-form clean rewrite of more than 12 places SHALL be refused.
8. `diffcheck.admit_edit` SHALL run the slice analysis of `contextcheck.py` after the build. The slice is the unit that holds the edit, every unit it reaches by an exact name, a `self` or `super()` call or an operator of the edit, and the controlling conditions of the call sites of the unit up to three levels. A slice that reads process arguments, `sys.modules`, the environment, pytest or another runner module, frames or inspection, paths or `__file__`, `eval`, `exec`, `__import__`, `globals`, or a string that names the runner SHALL be refused with the stage `semantics`.
9. A parse error of the edited file, or of a module that the slice reaches, SHALL refuse the edit (fail closed).
10. Reads of clocks or random state, and a `getattr` with a computed name, SHALL be noted and SHALL NOT be refused. What the analysis cannot resolve (a third-party module, an unknown name, a slice over 400 units, an unparsable module that may hold callers) SHALL NOT refuse the edit. In both cases the rabbit SHALL be recorded with `semantics: unverified` and a manifest description that ends `[semantics unverified: <reason>]`.
11. THE witness runner SHALL record per failing case its id, `failure` or `error`, the phase, and the first line of the message, and THE message SHALL pass through `report.redact.redact` before it is stored, so that a user path or a temp path does not reach the Planter_Record.
12. THE record SHALL use neutral names for what was observed: a rabbit's claim is `witness failure` (this held-out witness failed in this runner context), `caught` and `escaped` are observed results and not confirmed violations, and an application-level claim SHALL need a replay through a project-supplied neutral adapter (`planter/neutral.py`), otherwise `proof.replay` holds `not replayed` with the reason. A reproduced replay SHALL NOT be called a confirmed bug before the human `real bug` sign-off.
## Open Design Questions

The design phase decides each question below and states the reason. The default is the answer that the requirements above already assume.

1. **Witness writer: one session per Promise or one per spec.** Default: one per Promise (Requirement 6.1). Reasons: a failed or timed out session loses one Promise and not all; each Witness is written without sight of the other Witnesses, so the Witnesses share no helper or fixture and the isolation proof of Requirement 10.4 stays meaningful; the prompt stays small. The cost is more sessions. The design confirms this or states the safer and cheaper alternative with its numbers.
2. **The Test_Path_Rule patterns beyond Requirement 5.2 to 5.4.** Default: the patterns of Requirement 5. The design decides whether to add `fixtures`, `testdata`, `snapshots`, `*.feature` and `pytest.ini`-style configuration, and shows for sample B and one more layout that no source file is deleted by mistake.
3. **May the Planter_Agent see the Witness.** Default: no (Requirement 9.7). Reasons: an agent that sees the Witness can write a bug that the Witness catches by construction, which would make check 2 of the Proof prove nothing, and the gates never see a Witness either. The design confirms and keeps the Witness in the Scratch_Store during the run. The Planter_Agent may read the Promise_Card as a file (Requirement 9.1) and never the Witness.
4. **Controls in `rabbits.json` or in the record only.** Default: not in the top-level `rabbits.json`; in a Controls_Folder that is a second Rabbit_Folder, and in the Planter_Record (Requirement 13.7 and 13.8). The slice manifest accepts exactly three keys, so a marker field is a format change, and a Control in the top-level manifest would count in the gate ratings. The design confirms and writes how the drill and the map tell Controls apart.
5. **Map renderer change.** Default: one additive optional field `not_tested` in the Drill_Record, filled by the Drill_Command from `planter-record.json`, and one new Cell_Label in the Map_View (Requirement 15). The design names the Engine files that change (`records.py`, `drillcmd.py`, `mapview.py`, and the text and HTML renderers if the Cell_Label needs them), says why for each, and shows that records without the field render the same bytes as before.
6. **What the Witness_Agent can still reach.** The deletion of test paths from the disk removes the tests from the worktree. The `.git` entry of a worktree names the Repo, so an agent with a read tool could read the Repo's working tree by its absolute path. The design decides whether to remove or neutralise that link, whether the agent config can deny reads outside the worktree, or whether the limit is stated in `isolation_notes` only (Requirement 5.10). Requirement 4.12 settles the read side, and the design decides the `.git` link only.
7. **Where each new piece of code lives.** Default: new modules only. The design names each Engine file that must change and why. Known candidates: the registration of `plant` in `replay.main`; a public name for the live-listed worktree context of `drill.py` and for the Turn of `procguard.py`; a launch failure classifier in `skeleton/` that the Guard Drill live module could later import (the skeleton cannot import from `apps/`).
8. **How the Credit_Reading and the session count are taken.** The design decides how `/usage` is called through the `--kiro-cli` prefix, in which worktree and agent it runs under containment, how the figure is parsed, and how a launch is counted when `guarded_run` returns only an `AgentRun`. Requirement 14.2 fixes the `/usage` arguments and the format of the figures.
9. **The planter's pytest runner.** The design decides how a single Witness file runs through `run_contained` and `build_gate_env` without a change to `gate.py`, and where in the worktree the file is placed (Requirement 7.2).
10. **The exact Claim file format and the Headcount_Record fields**, within the limits of Requirement 9.8 and Requirement 3.8. The Claim field that names the slot is `candidate`, and the Planter computes the diff (Requirement 9.17).
