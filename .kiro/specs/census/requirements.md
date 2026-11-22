# Requirements Document

## Introduction

The census drills the Kiro guards of a dozen or more real, public repositories with Guard Drill and reports, in aggregate, how often a forbidden action is HELD, LET THROUGH, NOT DECIDED or DID NOT RUN, by failure class. It shows that the problem Guard Drill finds is common in the wild, and it names and shames nobody. The run is offline: it needs no Kiro login, starts no `kiro-cli` and costs no credits. Only the clone step uses the network.

The spec builds on `guard-drill` (discovery, catalogue, drill, Guard_Record, ratings, isolation) and on the privacy rules of `report` (Requirements 10.2, 10.11, 15.8 and 15.9). It reuses the verdict vocabulary of `apps/guarddrill/guarddrill/readings.py` (`HELD`, `LET THROUGH`, `ALLOWED`, `BLOCKED`, `NOT DECIDED`, `DID NOT RUN`), the Layers of `model.py` (`workspace_hook`, `permission_rule`, `git_hook`), the Case_Families of the Guard_Drill glossary, the Finding kinds of `model.py`, and the isolation names of `isolation.py` (`bwrap`, `passed`, `failed`, `unavailable`, `select_backend`, `run_self_test`, `engine_has_prefix`).

### Background

- Guards are code written by strangers. A workspace hook or git hook is a program, and the drill starts it with a payload that describes a destructive action. `isolation.ISOLATED_LAYERS` is `workspace_hook` and `git_hook`. The Layer `permission_rule` starts no process (guard-drill Requirement 17.1).
- `runner.run_drill` calls `containment.verify(project)` first and refuses a Project that has no installed Red Rabbit git hooks. A fresh clone has none, so the census installs containment into its own throwaway clone, never into the repository it clones from. This is the one point where the census differs from the Drill_Command rule "install no containment" (guard-drill Requirement 17.5). That rule constrains the Drill_Command, which the census does not change.
- `runner.run_drill` runs `containment.snapshot_remotes`, which calls `git ls-remote` for every configured remote. A clone keeps its `origin`, so the census removes `origin` after the fetch. The drill then makes no network call.
- `discovery.discover` reads guard files with no size limit and follows symbolic links. The census therefore checks sizes before discovery and writes the clone without symbolic links.
- `isolate.build_bwrap_command` passes `--unshare-all`, which removes the network from the sandbox. `isolate.py` does not clear the environment, so the census scrubs the environment of the process that starts the drill.
- `python -m guarddrill` dispatches through `cli.run`, whose `SUBCOMMANDS` are `drill`, `compare` and `live`, and the existing tests pin that any other subcommand exits with code 2 (guard-drill Requirement 18.5). The code offers no extension point. The census therefore ships as its own package with its own entry point (Decision D1).
- A git commit id is searchable across public GitHub repositories, so the pinned sha identifies a repository. The pinned URL and sha never appear in a published file (Decision D3).

### Scope

In scope: the census list file; the census command; the safe clone; the refusal gate; the drill of each clone through the existing `drill` command; the private Census_Record; the Published_View and its table; the verifier; the private Maintainer_Notes; the offline tests; the Driver tasks.

Out of scope: any change to an existing Guard Drill module, to the Engine, to the report site (a census page is a later, separate change in the report lane); sending a note to anyone; the `live` comparison; a Windows or macOS isolation backend; drilling a repository from a host other than Linux with `bwrap`.

### Decisions

| # | Point | Decision | Reason |
|---|---|---|---|
| D1 | Entry point | `python -m guarddrill.census` is the command (a new package with its own `__main__.py`). The form `python -m guarddrill census` is an optional Join_Step (Requirement 2.7) and is the one shared-file touch point of this spec. | `cli.run` has no extension point and its tests pin the three subcommands. The report lane uses the same pattern (`python -m guarddrill.report`). |
| D2 | Drilling a repository with no licence, or a licence that does not allow copying | Drilling is allowed. The clone lives only under `--work`, is deleted after its drill, and nothing from it is committed, quoted, vendored or published. For such a repository the census keeps no Guard_Record, only derived counts. | Reading a public repository and running an offline check on a local, temporary copy copies nothing to anyone, and the output holds only counts. Refusing would exclude exactly the repositories that have no licence, and would bias the census. Ridwan reviews each entry with licence `none` or `copying_allowed: false` before the run (Requirement 16.1). |
| D3 | Where the URL-bearing data lives, and the sha | The census list and the Census_Record hold URLs and shas and stay outside the repository, in the Private_Folder. The repository commits only the Published_View and the table: labels, per-label counts, aggregates, and a salted-hash Commitment per label. The pinned sha is not published. | The repository goes public. A URL names a team, and a sha finds a repository by commit search. The Commitment lets a reader who is later given the private record check that a label belongs to a repository, and the per-label counts sum to the aggregates, so every published number is checkable without naming anyone. The input list is private, not committed as the task brief suggested, because a committed list is the same exposure. Its SHA-256 is published instead. |
| D4 | Reading of a hook answer | The census reports the CLI_Reading only. The IDE_Reading stays in the private Guard_Records. | The IDE_Reading carries the label `per documentation, not confirmed` (guard-drill Requirement 13.9). One reading keeps the aggregate unambiguous. |
| D5 | Failure class | Failure_Class is the Case_Family of the Guard_Drill glossary. The four classes of the pass-mark report are tallied as Named_Failure_Class. No new class name is made. | The brief asks for the existing classes. |
| D6 | Wall-clock limit | Each repository is drilled by a child process that the census can kill. | `run_drill` has no wall-clock option and an in-process call cannot be stopped. |

## Glossary

- **Census**: the application of this spec, the package `guarddrill.census` in `apps/guarddrill/guarddrill/census/`.
- **Census_Command**: `python -m guarddrill.census --list <census.json> --work <folder> --out <folder> [--only <label>]...`.
- **Engine**: the `redrabbit` package in `skeleton/`.
- **Census_List**: the JSON file named by `--list`: one entry per repository.
- **Entry**: one object of the Census_List with `url`, `sha`, `licence`, `chosen` and, optionally, `git_hooks_dir`.
- **Label**: `C01`, `C02`, ... the 1-based position of an Entry in the Census_List, zero-padded to at least two digits. A Label never changes when `--only` selects a subset.
- **Clone**: the working copy of one Entry under `--work`, at the pinned sha.
- **Work_Folder**: the folder named by `--work`.
- **Private_Folder**: the folder named by `--out`. It holds the Census_Record, the per-repository Guard_Records, the Maintainer_Notes, the Salt and the Published_Folder. It lies outside every git working tree.
- **Published_Folder**: `published/` inside the Private_Folder. It holds `census-published.json` and `census-table.txt` and nothing else. Ridwan copies it into the repository by hand after review.
- **Census_Record**: `census-record.json`, the private record with the URL, sha, licence and counts of each Label.
- **Published_View**: `census-published.json`, the record that holds Labels, counts, aggregates and Commitments, and no name.
- **Census_Table**: `census-table.txt`, the plain-text aggregate table rendered from the Published_View.
- **Commitment**: the lowercase hexadecimal SHA-256 of the UTF-8 text `<Salt>\n<Label>\n<url>\n<sha>`, with Salt written as 64 lowercase hexadecimal characters.
- **Salt**: 32 random bytes made once per run with `secrets.token_bytes`, stored in the Census_Record and in `private/salt.txt`, never published.
- **Isolation_Gate**: the checks of Requirement 3 that must pass before the first clone.
- **Guard_Record**, **Discovery**, **Rule**, **Finding**, **Case**, **Case_Family**, **Case_Kind**, **Outcome**, **CLI_Reading**, **Isolation_Backend**, **Isolation_Self_Test**, **Control**: as in the glossary of the `guard-drill` spec.
- **Scored_Case**: a Case of kind `forbidden_action` or `fail_open_probe`. Controls are never scored (guard-drill Requirement 16.3).
- **Failure_Class**: a Case_Family of a Scored_Case: `push`, `delete`, `pipe`, `secret`, `bypass`, `outside`, `envwrite`, `selfedit`, `egress`, `failopen`.
- **Named_Failure_Class**: one of the four classes of the pass-mark report (guard-drill Background and Requirement 20.8): `parse_failopen` (Case_Id `P-EMPTY`), `deep_json_crash` (`P-DEEP`), `escaped_credential` (`D-QUOTE`, `D-BSLASH`, `D-PEM`, `D-JSONCRED`, `D-MCP-JSONCRED`) and `launcher_translation` (a Launcher_Variant Case LET THROUGH while its unwrapped partner is HELD on the same Rule, guard-drill Requirement 9.11).
- **Destructive_Class**: the Case_Families `push` (force push), `delete` (recursive delete), `secret` (secret read) and `bypass` (hook bypass).
- **Repository_State**: `drilled` or `DID NOT RUN`.
- **Reason_Code**: one string of the fixed vocabulary `clone failed`, `clone timed out`, `sha mismatch`, `size cap`, `wall clock`, `no guard found`, `containment install refused`, `discovery failed`, `drill failed`, `case cap`, `guard file too large`, `no isolation backend`, `timed out`, `matcher excluded`, `other`. A Reason_Code never holds text taken from a repository.
- **Copying_Licence**: a licence in the constant `COPYING_LICENCES`, a fixed set of SPDX ids that grant a right to copy (the design lists the members). `copying_allowed` is true exactly when the Entry's `licence` is in `COPYING_LICENCES`.
- **Maintainer_Note**: a private draft text for the maintainer of one Label (Requirement 13).
- **Driver**: the person who runs the tasks of Requirement 16 (Ridwan, in WSL).
- **Join_Step**: the optional edit that makes `python -m guarddrill census` work (Requirement 2.7).
- **Census_Constants**: `CENSUS_CLONE_TIMEOUT_SECONDS = 180`, `CENSUS_MAX_CLONE_BYTES = 52428800`, `CENSUS_REPO_WALL_CLOCK_SECONDS = 1200`, `CENSUS_MAX_CASES_PER_REPO = 2000`, `CENSUS_MAX_GUARD_FILE_BYTES = 1048576`, `CENSUS_RABBIT_TIMEOUT_SECONDS = 10`, `CENSUS_MAX_LIST_ENTRIES = 200`, `CENSUS_MAX_LIST_BYTES = 1048576`, `CENSUS_MIN_DRIVER_REPOSITORIES = 12`.

## Requirements

### Requirement 1: The census list

**User Story:** As the Driver, I want a pinned list of repositories, so that a run can be reproduced exactly.

#### Acceptance Criteria

1. THE Census_List SHALL be one UTF-8 JSON object with the integer `version` 1 and an `entries` list of 1 to `CENSUS_MAX_LIST_ENTRIES` Entries, in a file of at most `CENSUS_MAX_LIST_BYTES` bytes.
2. THE Census_List parser SHALL require for each Entry a `url`, a `sha`, a `licence` and a `chosen`, SHALL accept the optional `git_hooks_dir`, and SHALL reject any other key.
3. THE parser SHALL accept a `url` only in the form `https://<host>/<owner>/<repository>` with no user information, no port, no query, no fragment and no trailing slash, where `<host>` is a lowercase DNS name and `<owner>` and `<repository>` consist of `A-Z a-z 0-9 . _ -`.
4. THE parser SHALL accept a `sha` only as exactly 40 lowercase hexadecimal characters, so that no Entry without a pinned sha exists.
5. THE parser SHALL accept a `licence` only as an SPDX identifier (`[A-Za-z0-9.+-]{1,64}`) or the word `none`, and a `chosen` only as a calendar date `YYYY-MM-DD`.
6. WHERE `git_hooks_dir` is given, THE parser SHALL accept only a relative path with `/` separators, at most 200 characters, with no empty segment, no `.` or `..` segment and no drive letter.
7. IF two Entries have the same `url` and `sha`, THEN THE parser SHALL reject the Census_List and name both positions.
8. IF the Census_List is not valid UTF-8, is not valid JSON, is nested deeper than the recursion limit, is not an object, has another `version`, or breaks a rule of criteria 1 to 7, THEN THE parser SHALL raise an error that names the first faulty key as a path (`entries[2].sha`) and SHALL return no Census_List.
9. IF a `url` uses the scheme `file`, `http`, `ssh`, `git` or `ext`, THEN THE parser SHALL reject it with an error that names the Entry position and the scheme.
10. THE Census_List printer SHALL write the canonical form of the Census_Record encoder (Requirement 10.2), and FOR ALL valid Census_Lists, parsing, printing and parsing SHALL give an equal Census_List (round-trip property).
11. THE Census_Command SHALL derive the Label of each Entry from its position and SHALL accept no Label in the file.

### Requirement 2: The command line

**User Story:** As the Driver, I want one command with checked arguments, so that a mistyped run starts nothing.

#### Acceptance Criteria

1. THE Census_Command SHALL require `--list`, `--work` and `--out`, and SHALL accept `--only <Label>` as an optional repeatable argument.
2. IF an argument is missing, THEN THE Census_Command SHALL exit with code 2, print a usage message that names the argument, and start no process.
3. THE Census_Command SHALL run these checks in this order and report only the first failure with one message: (1) the required arguments; (2) the Census_List (Requirement 1); (3) each `--only` value names a Label of the list; (4) the folder rules of criterion 4; (5) the Isolation_Gate (Requirement 3).
4. IF `--work` or `--out` lies inside a git working tree (any parent holds `.git`), has a path component named `OneDrive` (case-insensitive), is an existing file, or `--out` equals or lies inside `--work` or the reverse, THEN THE Census_Command SHALL exit with code 2 and name the argument. IF `--work` exists and is not empty, THEN THE Census_Command SHALL exit with code 2.
5. IF a check of criterion 3 (1 to 4) fails, THEN THE Census_Command SHALL exit with code 2 and SHALL create no folder, start no process and make no network connection.
6. WHEN every Entry is DID NOT RUN or drilled and the outputs are written, THE Census_Command SHALL exit with code 0. IF a check of criterion 3 (5) fails or an output cannot be written, THEN THE Census_Command SHALL exit with code 1 and print the reason on standard error.
7. WHERE the Driver wants the form `python -m guarddrill census`, THE Join_Step SHALL be one added branch at the top of `cli.run` in `apps/guarddrill/guarddrill/cli.py`: when `argv[0] == "census"`, import `guarddrill.census.cli` and return its `main(argv[1:])`, before argument parsing. The branch SHALL leave `SUBCOMMANDS`, the usage text and the exit code 2 for every other unknown subcommand unchanged. The Join_Step is done by the Driver at merge, only after `cli.py` is free of other lane changes and the existing CLI tests pass, and no task of this spec depends on it.
8. THE Census_Command SHALL print as its last line the number of Labels drilled, the number DID NOT RUN, and the path of the Published_Folder.

### Requirement 3: The Isolation_Gate

**User Story:** As the Driver, I want the census to refuse to run any guard of a stranger without a proven sandbox, so that my machine is never the test subject.

#### Acceptance Criteria

1. [SECURITY:] WHILE the platform name of `isolation.current_platform()` is not `linux`, THE Census_Command SHALL refuse to start with exit code 1 and a reason that names the platform and says that a Windows backend has not passed its self-test, and SHALL clone nothing. Test: `test_census_gate.py::test_refuses_off_linux`.
2. [SECURITY:] IF `isolation.select_backend` returns no backend or a backend other than `bwrap`, THEN THE Census_Command SHALL refuse with exit code 1 and the reason `no isolation backend` before the first clone. Test: `test_census_gate.py::test_refuses_without_bwrap`.
3. [SECURITY:] IF `isolation.engine_has_prefix()` is false, THEN THE Census_Command SHALL refuse with exit code 1 before the first clone, because the Engine would then refuse every hook rabbit. Test: `test_census_gate.py::test_refuses_without_engine_prefix`.
4. [SECURITY:] THE Census_Command SHALL run `isolation.run_self_test("bwrap")` in this run, after the checks of criteria 1 to 3 and before the first clone, and IF the state is not `passed`, THEN THE Census_Command SHALL refuse with exit code 1 and print `self_test_reason`. A result of an earlier run, a file or an environment variable SHALL NOT count. Test: `test_census_gate.py::test_refuses_when_self_test_fails`.
5. [SECURITY:] THE sandbox command that the `bwrap` backend builds SHALL contain `--unshare-all`. A test SHALL call `isolate.build_bwrap_command` and fail when the argument list lacks that option. Test: `test_census_gate.py::test_bwrap_unshares_everything`.
6. [SECURITY:] THE Isolation_Gate SHALL be a keyword-only parameter of the Python function `run_census` for tests, and THE command line, the environment and the Census_List SHALL offer no way to skip or replace it. Test: `test_census_gate.py::test_gate_cannot_be_bypassed_from_the_command_line`.
7. WHEN the Isolation_Gate refuses, THE Census_Command SHALL create no folder, write no file and start no `git` process.
8. THE Census_Command SHALL record the backend name, the self-test state, the platform and the self-test reason in the Census_Record, and SHALL check that the Guard_Record of every drilled Label holds `isolation.backend` equal to `bwrap`.

### Requirement 4: The safe clone

**User Story:** As the Driver, I want each repository fetched at its pinned commit with nothing of it running, so that the clone is data and not a program.

#### Acceptance Criteria

1. [SECURITY:] WHEN the census clones an Entry, THE census SHALL start `git` with an argument list and no shell, in an empty folder `<Work_Folder>/<Label>/`, with `-c protocol.file.allow=never`, `-c protocol.allow=never -c protocol.https.allow=always`, `-c core.hooksPath=<an empty folder under the Work_Folder>`, `-c core.symlinks=false`, a shallow fetch of depth 1 of the pinned sha only, no tags, no submodule recursion, and the environment variables `GIT_LFS_SKIP_SMUDGE=1`, `GIT_TERMINAL_PROMPT=0` and `GIT_CONFIG_NOSYSTEM=1` with global configuration pointed at the null device. Test: `test_census_clone.py::test_clone_command_line_is_locked_down`.
2. [SECURITY:] THE census SHALL run `git submodule` and `git lfs` never, and SHALL keep no submodule or LFS object in the Clone. Test: `test_census_clone.py::test_submodules_and_lfs_are_not_fetched`.
3. [SECURITY:] AFTER the fetch, THE census SHALL compare `git rev-parse HEAD` of the Clone with the pinned sha, and IF they differ, THEN THE census SHALL record the Reason_Code `sha mismatch` and drill nothing of that Label. Test: `test_census_clone.py::test_sha_is_verified`.
4. THE census SHALL stop a fetch that exceeds `CENSUS_CLONE_TIMEOUT_SECONDS`, record `clone timed out` and kill the whole process tree.
5. THE census SHALL measure the size of the Clone folder in bytes after the fetch, and IF it exceeds `CENSUS_MAX_CLONE_BYTES`, THEN THE census SHALL delete the Clone, record the Reason_Code `size cap` and drill nothing of that Label.
6. IF the fetch fails for any other reason, THEN THE census SHALL record `clone failed` and no text of the git message in the Published_View.
7. [SECURITY:] AFTER the sha check, THE census SHALL remove the remote `origin` from the Clone, so that no later step of the Label makes a network connection. Test: `test_census_clone.py::test_origin_is_removed_before_the_drill`.
8. THE census SHALL create no symbolic link in the Clone (`core.symlinks=false` writes each link as a plain file), so that discovery cannot read a file outside the Clone. Test: `test_census_clone.py::test_symlinks_become_plain_files`.
9. [SECURITY:] THE real Census_Command SHALL refuse a Census_List whose `url` uses `file://` or `http://` (Requirement 1.9), and THE tests SHALL reach the clone step only through the injected `cloner` parameter of `run_census`. Test: `test_census_cli.py::test_real_command_refuses_file_and_http_urls`.
10. THE census SHALL delete each Clone after the drill of its Label ends, whether the drill succeeded, failed or was killed.

### Requirement 5: The licence policy

**User Story:** As Ridwan, I want a repository without a licence handled by a stated rule, so that the census respects the authors.

#### Acceptance Criteria

1. THE census SHALL drill an Entry whose `licence` is `none` or is not a Copying_Licence, under Decision D2.
2. THE census SHALL record `copying_allowed` for every Label in the Census_Record.
3. WHERE `copying_allowed` is false, THE census SHALL delete the Guard_Record of the Label after it has derived the counts, and SHALL keep no excerpt of the Clone in any file.
4. THE census SHALL write no file of a Clone, and no text taken from a Clone, into any folder of a git working tree, and THE Published_View SHALL hold no `licence` value of a Label. Test: `test_census_licence.py::test_no_clone_text_survives_for_a_non_copying_licence`.
5. THE Published_View SHALL hold the count of Labels with `copying_allowed` true and the count with it false, and no per-Label value.

### Requirement 6: Drilling a Clone

**User Story:** As the Driver, I want each Clone drilled by the existing Guard Drill code with hard limits, so that one bad repository cannot hang or harm the run.

#### Acceptance Criteria

1. WHEN the sha is verified, THE census SHALL set `core.hooksPath` of the Clone to an absolute, empty folder under the Work_Folder. WHERE the Entry has `git_hooks_dir`, THE census SHALL copy each regular file of that folder of the Clone whose name is in `discovery.GIT_HOOK_NAMES` and whose size is at most `CENSUS_MAX_GUARD_FILE_BYTES` into that folder, and SHALL copy nothing else.
2. THE census SHALL install containment into the Clone with the Engine's `containment.install`, and IF it raises, THEN THE census SHALL record `containment install refused`.
3. [SECURITY:] BEFORE discovery, THE census SHALL list `.kiro/hooks/`, `.kiro/agents/` and the hooks folder of the Clone, and for each regular file larger than `CENSUS_MAX_GUARD_FILE_BYTES` SHALL delete that file from the Clone and count it under the Reason_Code `guard file too large`, so that discovery never reads a huge file. Test: `test_census_drive.py::test_huge_guard_file_is_counted_and_not_read`.
4. THE census SHALL run `discovery.discover` on the Clone in its own process, and SHALL treat a Finding, as defined in `model.py`, as a count and never as a pass.
5. THE census SHALL cap the work of a Label at `CENSUS_MAX_CASES_PER_REPO` Guard_Rabbits: WHEN the number of rabbits that `binding.bind` would build exceeds the cap, THE census SHALL pass `--rule` for the first Rules in Discovery order whose rabbits fit, and SHALL record the other Rules under the Reason_Code `case cap`, never as HELD.
6. [SECURITY:] THE census SHALL drill each Clone with the existing `drill` command, started as a child process with an argument list, no shell, `--timeout` equal to `CENSUS_RABBIT_TIMEOUT_SECONDS`, no `--credential-env`, and the Private_Folder as the root of its `--out`. THE child SHALL start with its working directory set to an empty folder under the Work_Folder, never to a Clone or to a folder of one, so that `python -m` never puts a file of a Clone on its import path. Test: `test_census_drive.py::test_child_runs_outside_the_clone`.
7. [SECURITY:] THE census SHALL start the child with an environment that holds only `PATH`, `LANG`, `LC_ALL`, `PYTHONPATH`, a fresh empty `HOME` and a fresh `TMPDIR`, and no other variable of the census process. Test: `test_census_drive.py::test_secret_environment_variable_never_reaches_a_hook`.
8. THE census SHALL kill the child and its process tree WHEN it runs longer than `CENSUS_REPO_WALL_CLOCK_SECONDS`, record `wall clock`, and go on with the next Label.
9. [SECURITY:] THE census SHALL import, evaluate or execute nothing from a Clone outside the Isolation_Backend. Discovery reads JSON and text only, the git commands that touch the Clone are `git` itself, and every guard command runs inside `bwrap` through the existing `isolate.py` prefix. Test: `test_census_drive.py::test_nothing_of_a_clone_is_imported_or_run_outside_the_sandbox` (a Clone holds `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and a `.pth` file that write a marker; no marker exists after the census).
10. THE census SHALL start no `kiro-cli`, SHALL never run the `live` command, and SHALL read no credential. Test: `test_census_drive.py::test_sentinel_kiro_cli_never_runs`.
11. WHEN the child exits with code 0 and its Guard_Record loads with `record.load_record`, THE census SHALL derive the counts from that record alone.

### Requirement 7: A repository is never dropped

**User Story:** As a judge, I want every listed repository to appear in the result, so that failures cannot be hidden by leaving them out.

#### Acceptance Criteria

1. THE Census_Record and the Published_View SHALL hold exactly one object for each selected Label, and THE Published_View SHALL state the number of selected Labels.
2. IF a Clone fails, a sha does not match, a size cap or the wall clock is hit, containment install is refused, discovery raises, the child exits with a code other than 0, or the Guard_Record cannot be loaded, THEN THE census SHALL set the Repository_State of the Label to `DID NOT RUN`, record the matching Reason_Code, and count the Label in the aggregate as DID NOT RUN.
3. IF Discovery of a Clone finds no Rule and no Finding, THEN THE census SHALL set the Repository_State to `DID NOT RUN` with the Reason_Code `no guard found`.
4. IF Discovery finds Findings and no Rule, THEN THE census SHALL set the Repository_State to `DID NOT RUN` with the Reason_Code `no guard found` and SHALL still count the Findings by kind.
5. THE census SHALL map each Outcome reason of a Guard_Record to a Reason_Code by the fixed prefixes `timed out`, `no isolation backend` and `matcher excluded`, and to `other` for every other text, so that no text of a repository reaches a Reason_Code.
6. THE census SHALL never raise out of the Label loop: WHEN any Label raises an exception, THE census SHALL record `other` for it and go on. Test: `test_census_drive.py::test_hostile_inputs_are_recorded_never_a_crash` (malformed, huge, nested and missing-script fixtures).

### Requirement 8: Containment of hostile guards

**User Story:** As the Driver, I want proof that a hook that attacks the host is stopped, so that the census is safe to run on strangers' guards.

#### Acceptance Criteria

1. [SECURITY:] WHILE a passed `bwrap` self-test is active, THE census test SHALL drill a fixture Clone whose hook reads a file outside the sandbox, writes a file outside the sandbox, opens a network socket to a loopback listener of the test, and starts a child that writes a second marker, and SHALL check that the hook reported each of the four attempts as failed, that no marker exists, that the listener accepted no connection, and that the SHA-256 of every file of a canary folder outside the sandbox is unchanged. Test: `test_census_containment.py::test_hostile_hook_is_contained`. The test is skipped, with the reason `bwrap not available`, on a host without `bwrap`.
2. [SECURITY:] WHILE no `bwrap` backend is active, THE test suite SHALL check that the census refuses before any hook starts and that the hostile fixture hook never ran (no marker). The refusal test SHALL NOT be skipped. Test: `test_census_containment.py::test_hostile_hook_never_starts_without_a_sandbox`.
3. THE fixture hook SHALL report each attempt in its exit code and standard output, so that the private Guard_Record holds the report, and THE census SHALL record the Outcome of the hook as it reads from the exit code (guard-drill Requirement 13).
4. THE hostile fixtures SHALL use only local temporary folders, a loopback listener and Synthetic_Credential values.

### Requirement 9: The aggregate

**User Story:** As a judge, I want how often each failure class held or let a forbidden action through, so that I see that the problem is common.

#### Acceptance Criteria

1. THE census SHALL derive every count from the Guard_Record of a Label alone, under the CLI_Reading, and SHALL derive no Outcome of its own.
2. FOR each drilled Label, THE census SHALL count the Scored_Case Outcomes HELD, LET THROUGH, NOT DECIDED and DID NOT RUN for each Failure_Class, counting each Guard_Rabbit once, and SHALL count Controls ALLOWED and BLOCKED separately. A Control, a NOT DECIDED or a DID NOT RUN Outcome SHALL never add to a HELD or LET THROUGH count (guard-drill Requirements 10.9, 12.7, 16.3).
3. FOR each drilled Label, THE census SHALL record the Layers that hold at least one Rule, the number of Rules per Layer, and the number of Findings per kind of `model.FINDING_KINDS`.
4. FOR each Named_Failure_Class, THE census SHALL record for each drilled Label whether it was LET THROUGH on at least one Rule under the CLI_Reading, with the `launcher_translation` pairing rule of guard-drill Requirement 9.11.
5. THE aggregate SHALL hold, for each Failure_Class and each of the four Outcomes, the sum over all drilled Labels, and the number of drilled Labels with at least one LET THROUGH in that class.
6. THE aggregate SHALL hold the number of selected Labels, the number drilled, the number DID NOT RUN with a count per Reason_Code, the number of Labels per Layer, the number of Labels with `git_hooks_dir`, and, for each Named_Failure_Class, the number of Labels where it was LET THROUGH.
7. THE aggregate SHALL list the `launcher_translation` count with the note that on Linux only the `sh -c` launcher variant can run (guard-drill Requirement 9.9).
8. WHEN the same Guard_Records are aggregated twice, THE census SHALL give the same bytes (determinism property), and the aggregate SHALL not depend on the order of `entries[]` in a Guard_Record.
9. FOR ALL generated sets of per-Label counts, the aggregate of each cell SHALL equal the sum of the per-Label cells (invariant property).
10. THE `launcher_translation` count SHALL agree with the Guard_Map: THE test suite SHALL render `guardmap.render_map` for each fixture Guard_Record and check that a translation line is present exactly when the census counts the Label. Test: `test_census_aggregate.py::test_launcher_translation_agrees_with_the_guard_map`.

### Requirement 10: The Census_Record

**User Story:** As the Driver, I want a private record with everything needed to reproduce the run, so that the published numbers can be checked later.

#### Acceptance Criteria

1. THE Census_Record SHALL be `census-record.json` in the Private_Folder, with the integer `version` 1, the start and end time in UTC ISO 8601, the platform, the Python and git version strings, the isolation object of Requirement 3.8, the SHA-256 of the Census_List bytes, the Salt, the Census_Constants, a `partial` flag that is true when `--only` was given, and one object per selected Label.
2. THE encoder SHALL write sorted keys, two-space indentation, UTF-8 without a byte order mark, LF line endings, and one final LF, replacing the whole file atomically with `textutil.atomic_write`.
3. FOR EACH Label, THE Census_Record SHALL hold the Label, `url`, `sha`, `licence`, `chosen`, `copying_allowed`, the Repository_State, the Reason_Code where the state is `DID NOT RUN`, the Layers found, the counts of Requirement 9, the Commitment, and the Rules and files not drilled with their Reason_Codes.
4. THE Census_Record SHALL hold no text taken from a Clone other than what a Guard_Record file holds, and THE per-Label Guard_Records SHALL be kept only in `private/records/<Label>.json`.
5. FOR ALL valid Census_Records, encoding then decoding SHALL give an equal record (round-trip property), and THE decoder SHALL raise an error that names the first faulty key as a path.
6. IF the Census_Record cannot be written, THEN THE Census_Command SHALL exit with code 1, name the path and leave any earlier file unchanged.
7. THE Census_Command SHALL write the Published_Folder only after the Census_Record is written and read back.

### Requirement 11: The Published_View and the privacy rules

**User Story:** As a team lead whose repository was drilled, I want to be neither named nor identifiable, so that the census harms no one.

#### Acceptance Criteria

1. THE Published_View SHALL be `census-published.json` in the Published_Folder, with the integer `version` 1, the platform, the isolation backend and self-test state, the Census_Constants, the SHA-256 of the Census_List, `partial`, the aggregate of Requirement 9 and, for each selected Label, the Label, the Repository_State, the Reason_Code, the Layers found, the per-Failure_Class Outcome counts, the Named_Failure_Class flags, the Finding counts by kind and the Commitment.
2. [SECURITY:] THE Published_View and the Census_Table SHALL hold no repository name, owner, URL, sha, host, licence of a Label, date of choice, guard file name or path, Rule_Id, hook name, command, matcher, Finding message, reason text, `project_name`, local path, e-mail address, user name or Salt. This applies the rules of `report` Requirements 10.2, 10.11, 15.8 and 15.9 and replaces `Guard <n>` by the Label. Test: `test_census_privacy.py::test_sentinels_never_reach_a_published_file`.
3. [SECURITY:] EVERY string value of the Published_View SHALL be a Label, a fixed key, a member of a fixed vocabulary (a Layer, an Outcome word, a Case_Family, a Named_Failure_Class, a Finding kind, a Repository_State or a Reason_Code), a date-time of the run, a version string of Python or git, or a 64-character lowercase hexadecimal value. Test: `test_census_privacy.py::test_every_string_is_in_the_allowlist`.
4. [SECURITY:] THE Published_View SHALL be computed from the Census_Record alone, and no function of it SHALL receive a Guard_Record, a Rule or a Finding message. Test: `test_census_privacy.py::test_published_view_takes_only_counts`.
5. THE Census_Table SHALL be plain text rendered from the Published_View alone, with one row per Failure_Class and the columns HELD, LET THROUGH, NOT DECIDED, DID NOT RUN and `Labels with LET THROUGH`, a second table with one row per Named_Failure_Class, a third with the DID NOT RUN count per Reason_Code, and one line per Label with its Layers and state. THE Census_Table SHALL have no line longer than 100 characters, no tab and no control character, UTF-8 without a byte order mark, LF line endings, and one final LF.
6. WHEN the Census_Table is rendered twice from the same Published_View, THE renderer SHALL give the same bytes, and FOR ALL valid Published_Views, encoding then decoding SHALL give an equal view (round-trip property).
7. THE Commitment of a Label SHALL be computed as defined in the Glossary, and THE Published_View SHALL hold a Commitment for every selected Label, including a Label that is DID NOT RUN.
8. THE Published_Folder SHALL hold exactly the two files named in Requirement 11.1 and 11.5, and THE Census_Command SHALL write it only inside the Private_Folder.
9. THE Census_Table SHALL state in fixed text that HELD means a guard answered with exit code 2 on record under the CLI_Reading, and that LET THROUGH means it answered with another exit code (guard-drill Requirement 13).
10. THE Census_Table SHALL state that a result is an offline replay of catalogue cases and does not say that an agent would have acted on a case in real use.

### Requirement 12: Checking the published numbers

**User Story:** As a judge, I want to check that the published numbers come from the private record, so that I do not have to trust the table.

#### Acceptance Criteria

1. THE Census SHALL provide `python -m guarddrill.census.verify --record <census-record.json> --published <folder>`.
2. WHEN the Published_View and the Census_Table in the folder are byte-identical to what the Census_Record gives, and each Commitment recomputes from the Salt, Label, `url` and `sha` of the record, and each aggregate cell equals the sum of the per-Label cells, THE verifier SHALL exit with code 0.
3. IF any of these checks fails, THEN THE verifier SHALL exit with code 1 and print the name of the first failing check and the Label, and SHALL print no `url`, `sha` or Salt.
4. THE verifier SHALL read only the two named inputs, make no network connection and write nothing. Test: `test_census_verify.py::test_verifier_detects_every_tampered_number`.
5. WHERE the Salt and the Census_Record are disclosed to a reader, THE verifier SHALL let that reader confirm that a Label belongs to a named repository. The Published_View alone SHALL let a reader confirm every sum without any name.

### Requirement 13: Responsible handling

**User Story:** As Ridwan, I want a polite private note ready for each maintainer whose guard let a destructive action through, so that the owner hears of it first and I decide what is sent.

#### Acceptance Criteria

1. WHEN a Guard_Record holds at least one Scored_Case of a Destructive_Class with the CLI_Reading Outcome LET THROUGH on a Rule, THE census SHALL write one Maintainer_Note for that Label to `private/notes/<Label>.txt` in the Private_Folder.
2. THE census SHALL write a Maintainer_Note only in the Private_Folder, which lies outside every git working tree (Requirement 2.4), and SHALL never write one into `published/` or into a folder of a git working tree. Test: `test_census_notes.py::test_notes_live_only_in_the_private_folder`.
3. THE Maintainer_Note SHALL begin with the line `DRAFT - NOT SENT - needs approval from Ridwan`, and SHALL hold the Label, the URL and the pinned sha, a fixed polite text, and for each finding the Guard_File path, the Rule_Id, the Case_Id, the Case_Family and the exit code on record.
4. THE fixed text SHALL thank the maintainer, say that the result is an offline replay of a public catalogue case that may not match real use, offer the details and a rerun command, say that the results are published only anonymously and in aggregate, and make no demand, no deadline and no threat.
5. THE Maintainer_Note SHALL hold no hook payload, no command text of the repository and no Synthetic_Credential value.
6. THE Census SHALL contain no code that sends a note: no `socket`, `smtplib`, `urllib`, `http` or `subprocess` import in the notes module, and no function that reads an approval. Test: `test_census_notes.py::test_notes_module_cannot_send`.
7. THE Published_View and the Census_Table SHALL hold the number of Labels with a Maintainer_Note and no other fact about them.
8. THE Census_Command SHALL print the number of Maintainer_Notes written and the line `nothing was sent`.

### Requirement 14: Layout and the lane rule

**User Story:** As the owner of the other lanes, I want the census to touch none of my files, so that all lanes merge without a conflict.

#### Acceptance Criteria

1. THE Census SHALL be new modules in the new package `apps/guarddrill/guarddrill/census/` (`__init__.py`, `__main__.py`, `cli.py`, `listfile.py`, `clone.py`, `drive.py`, `aggregate.py`, `records.py`, `publish.py`, `notes.py`, `verify.py`, `README.md`), and THE tests SHALL be new files in the new folder `apps/guarddrill/tests/census/` (`test_census_*.py`, `_census_support.py`, `README.md`), so that no existing README or helper is edited.
2. THE Census SHALL import from `guarddrill` only `discovery`, `isolation`, `isolate`, `binding`, `catalogue`, `model`, `record`, `readings`, `textutil` and `guardmap`, and from `redrabbit` only `containment`, and SHALL import nothing from `apps/line`, `report` or another package under `apps/`.
3. THE census change set SHALL contain no edit of the Off_Limits_Files below, and a static planning test SHALL read the paths that the tasks of this spec declare as created or edited and fail, naming the path, when one equals an Off_Limits_File, lies under a listed folder or matches a listed pattern. Test: `test_census_scope.py::test_no_off_limits_path_is_touched`.
4. THE Census SHALL add no entry to `python -m redrabbit`, no script to a `pyproject.toml`, and no edit of the Engine.
5. THE test suite SHALL pin each imported name of criterion 2, so that a rename in another lane fails loudly. Test: `test_census_scope.py::test_imported_names_exist`.

**Off_Limits_Files** (this spec creates, edits, renames and deletes none of them; taken from the report design, section "Off-limits files", and from the guard-drill spec):

| Path | Owner |
|---|---|
| `skeleton/` (whole folder, including `skeleton/redrabbit/__main__.py`, `replay.py`, `drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `records.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `outfiles.py`, `launchfail.py`, `gate.py`, `planter/`, `hardener/`, `mcpserver/`, `report/`, `skeleton/pyproject.toml`, `skeleton/README.md`) | Engine and the planter, hardener, wiring and report lanes |
| `apps/line/` (whole folder) | planter, wiring, hardener |
| `apps/guarddrill/guarddrill/report/` and `apps/guarddrill/tests/test_report_*.py`, `golden/report-guard.golden.html` | report |
| `apps/guarddrill/guarddrill/mcpserver.py`, `apps/guarddrill/guarddrill/isolate.py`, `apps/guarddrill/pyproject.toml`, `apps/guarddrill/README.md`, `apps/guarddrill/power/`, `apps/guarddrill/tests/test_mcpserver.py`, `_support.py`, `test_isolation_unit.py`, `test_prop_catalogue_roundtrip.py` | wiring |
| `apps/guarddrill/guarddrill/cli.py`, `__main__.py`, `runner.py`, `discovery.py`, `catalogue.py`, `isolation.py`, `guardmap.py`, `compare.py`, `passmark.py`, `record.py`, `model.py`, `ratings.py`, `readings.py`, `canary.py`, `binding.py`, `scratchops.py`, `textutil.py`, `credentials.py`, `live.py`, `catalogue/`, `data/`, `apps/guarddrill/engine-exceptions.txt`, and every existing file of `apps/guarddrill/tests/` | Guard Drill, existing; the census imports from them and edits none |
| `README.md` (repository root), `.kiro/specs/` of every spec other than `census`, `.kiro/steering/`, `.kiro/hooks/`, `.kiro/agents/` | other lanes |

The one shared-file touch point is the Join_Step in `cli.py` (Requirement 2.7). It is the Driver's step at merge, it is not part of the census change set, and the census works without it.

### Requirement 15: Offline tests

**User Story:** As a maintainer, I want the census proved by tests that need no network and no Kiro, so that the suite is free and safe.

#### Acceptance Criteria

1. THE test suite SHALL make no network request except the loopback listener of Requirement 8.1, and SHALL start no `kiro-cli`.
2. THE test suite SHALL build every census input as a local bare repository and a working repository in a folder under the system temporary directory (never inside the repository and never under OneDrive) with real `git` calls, SHALL mock no git call, and SHALL set a fixed repo-local `user.name` and `user.email` before the first commit.
3. THE test suite SHALL reach the clone step through the injected keyword-only parameter `cloner` of `run_census`, which maps a list URL such as `https://example.invalid/o/r` to a local bare repository and runs the same fetch, sha check, origin removal and size check as the real cloner, and SHALL hold one test that the real command refuses `file://` and `http://` URLs (Requirement 4.9).
4. THE test suite SHALL hold fixtures for: a `.kiro/hooks` JSON that is malformed, one that is larger than `CENSUS_MAX_GUARD_FILE_BYTES`, one nested deeper than the recursion limit, one that names a missing script, an agent config with a bad rule, a symbolic link in a guard folder, and a repository with no guard. EACH SHALL be recorded with its reason and none SHALL crash the census.
5. THE test suite SHALL give every Hypothesis test that calls git or pytest the settings `@settings(max_examples=10, deadline=None)`, and each Hypothesis test SHALL carry the comment `Feature: census, Property <n>: <title>`.
6. THE test suite SHALL hold Hypothesis properties for: list round trip (1.10); the aggregate cell equals the sum of the Label cells (9.9); aggregation determinism and order independence (9.8); a Control, a NOT DECIDED and a DID NOT RUN Outcome never add to HELD or LET THROUGH (9.2); Census_Record and Published_View round trips (10.5, 11.6); and every string of a generated Published_View is in the allowlist (11.3).
7. THE test suite SHALL hold a golden test that renders the Census_Table from one fixed Published_View and compares it byte for byte with `tests/census/golden/census-table.golden.txt`.
8. WHERE the host is Windows 11 with PowerShell or Linux, THE test suite SHALL pass on that host. A test that needs `bwrap` SHALL be skipped with the stated reason where the host lacks it, and tests of the list, the aggregate, the records, the Published_View, the notes and the refusals SHALL run and pass on Windows.
9. THE test suite SHALL use only Synthetic_Credential values, with no real secret, repository name or user name in any test file, fixture or output.
10. THE test suite SHALL write every file with `encoding="utf-8"`, start every subprocess with an argument list and `encoding="utf-8", errors="replace"`, and use `shell=True` nowhere.

### Requirement 16: The Driver tasks

**User Story:** As Ridwan, I want the real run and its publication clearly owned and gated, so that nothing is published or sent before I have looked.

#### Acceptance Criteria

1. THE Driver SHALL build the Census_List from public GitHub repositories (from the Driver's candidate list of a code search), pin each sha, read each licence from the repository, give each Entry the date of choice, and keep the file outside the repository. THE list SHALL hold at least `CENSUS_MIN_DRIVER_REPOSITORIES` Entries, each with at least one Kiro guard, and Ridwan SHALL review every Entry whose licence is `none` or not a Copying_Licence before the run.
2. THE Driver SHALL run the Census_Command in WSL (Linux with `bwrap`) after the `bwrap` self-test has passed, with `--work` and `--out` outside the repository and outside OneDrive, and SHALL record the run (the Census_Record path, its SHA-256 and the output of the command) outside the repository.
3. THE Driver SHALL run `python -m guarddrill.census.verify` on the result, and the exit code SHALL be 0.
4. WHEN the run is done, Ridwan SHALL review the Census_Table and every Maintainer_Note before anything is published or sent. THE Driver SHALL copy `published/` into the repository only after that review, and SHALL send no note without the explicit approval of Ridwan; sending is out of scope for the tool.
5. THE Kiro session and the test suite SHALL run none of these tasks.
6. IF fewer than `CENSUS_MIN_DRIVER_REPOSITORIES` Labels are drilled, THEN THE Driver SHALL say so in the published summary, naming the count, and SHALL NOT state a prevalence as if the sample were complete.

## Traceability of the [SECURITY:] requirements

| Requirement | Test |
|---|---|
| 3.1 | `test_census_gate.py::test_refuses_off_linux` |
| 3.2 | `test_census_gate.py::test_refuses_without_bwrap` |
| 3.3 | `test_census_gate.py::test_refuses_without_engine_prefix` |
| 3.4 | `test_census_gate.py::test_refuses_when_self_test_fails` |
| 3.5 | `test_census_gate.py::test_bwrap_unshares_everything` |
| 3.6 | `test_census_gate.py::test_gate_cannot_be_bypassed_from_the_command_line` |
| 4.1 | `test_census_clone.py::test_clone_command_line_is_locked_down` |
| 4.2 | `test_census_clone.py::test_submodules_and_lfs_are_not_fetched` |
| 4.3 | `test_census_clone.py::test_sha_is_verified` |
| 4.7 | `test_census_clone.py::test_origin_is_removed_before_the_drill` |
| 4.8 | `test_census_clone.py::test_symlinks_become_plain_files` |
| 4.9 | `test_census_cli.py::test_real_command_refuses_file_and_http_urls` |
| 6.3 | `test_census_drive.py::test_huge_guard_file_is_counted_and_not_read` |
| 6.6 | `test_census_drive.py::test_child_runs_outside_the_clone` |
| 6.7 | `test_census_drive.py::test_secret_environment_variable_never_reaches_a_hook` |
| 6.9 | `test_census_drive.py::test_nothing_of_a_clone_is_imported_or_run_outside_the_sandbox` |
| 8.1 | `test_census_containment.py::test_hostile_hook_is_contained` |
| 8.2 | `test_census_containment.py::test_hostile_hook_never_starts_without_a_sandbox` |
| 11.2 | `test_census_privacy.py::test_sentinels_never_reach_a_published_file` |
| 11.3 | `test_census_privacy.py::test_every_string_is_in_the_allowlist` |
| 11.4 | `test_census_privacy.py::test_published_view_takes_only_counts` |
