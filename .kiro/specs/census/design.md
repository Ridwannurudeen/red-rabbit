# Design Document

## Overview

The census drills the Kiro guards of a pinned list of public repositories with the existing Guard Drill code, and publishes only anonymous aggregate counts. It is a new package, `guarddrill.census`, started as `python -m guarddrill.census`. It imports from `guarddrill` and from `redrabbit.containment` and changes none of them.

For each Entry of a private list the census:

1. clones the pinned sha into a throwaway folder with a locked-down `git` call,
2. removes `origin`, installs containment and bounds the guard files,
3. starts the existing `drill` command as a killable child process,
4. derives counts from the resulting Guard_Record (CLI_Reading only),
5. deletes the Clone.

It then writes a private Census_Record, a Published_View and a Census_Table, plus private Maintainer_Notes. `census.verify` recomputes the published files from the private record.

### Design decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | Own package and entry point `python -m guarddrill.census`. The `python -m guarddrill census` form is the Driver's optional Join_Step. | `cli.run` has no extension point and its tests pin three subcommands (Requirement 2.7, Decision D1). |
| D2 | A repository with licence `none` or a non-copying licence is drilled. Its Clone lives only under `--work` and is deleted after the drill. Its Guard_Record is deleted after counts are derived. Nothing from it is committed or published. | Reading a public repository and running an offline check on a temporary local copy copies nothing to anyone. Refusing would bias the sample toward licensed repositories (Requirement 5). |
| D3 | URL, sha, licence and Salt live only in the Private_Folder (`census-record.json`, `private/salt.txt`) and in the private list. The repository receives only `published/`: Labels, counts, aggregates, a salted Commitment per Label and the SHA-256 of the list. | A URL names a team and a sha finds a repository by commit search. The Commitment lets a reader who is later given the private record confirm a Label. The per-Label counts let any reader check every sum without names (Requirements 11, 12). |
| D4 | Only the CLI_Reading is counted. | The IDE_Reading is labelled "per documentation, not confirmed" and would make the aggregate ambiguous. |
| D5 | Failure_Class is the Case_Family. The four Named_Failure_Classes of the pass-mark report are tallied as flags. | No new class names. |
| D6 | The drill of each Clone runs in a child process the census can kill. | `run_drill` has no wall-clock option. |
| D7 | The Published_View is computed from the Census_Record by a function that accepts only plain count structures, never a Guard_Record. | Makes the privacy rule structural, not a filter (Requirement 11.4). |
| D8 | Every published string comes from a fixed allowlist (vocabulary, Label, hex, date-time, version string). | A closed vocabulary is checkable by test for every generated view (Requirement 11.3). |
| D9 | The Isolation_Gate is a keyword-only parameter of `run_census`. The command line, environment and list cannot reach it. | A bypass that exists only in Python tests cannot be used by the Driver (Requirement 3.6). |

### Research summary

The design reads these existing modules. Names are as found in the code.

- `isolation.py` (read in full): `BACKEND_BWRAP = "bwrap"`, `SELF_TEST_PASSED/FAILED/UNAVAILABLE`, `REFUSAL_REASON = "no isolation backend"`, `ISOLATED_LAYERS = ("workspace_hook", "git_hook")`, `current_platform() -> str` (`"linux"` on Linux), `select_backend(platform, which) -> str | None`, `run_self_test(backend, platform=None) -> IsolationState`, `engine_has_prefix() -> bool`, `launcher_prefix(backend)`, `refuse_unisolated(bound, state, engine_accepts_prefix)`. `IsolationState` has the fields `backend`, `self_test`, `platform`, `prefix`, `self_test_reason`. Task 1 pins these names by test.
- `readings.py`: `HELD`, `LET_THROUGH`, `ALLOWED`, `BLOCKED`, `NOT_DECIDED`, `DID_NOT_RUN`.
- `model.py`: `Layer` (`workspace_hook`, `permission_rule`, `git_hook`), `FINDING_KINDS`, `Finding`, `Rule`, `Discovery`, `GuardFile`.
- `discovery.py`: `GIT_HOOK_NAMES`, `HOOKS_DIR = ".kiro/hooks"`, `AGENTS_DIR = ".kiro/agents"`, `discover`.
- `record.py`: `load_record`, `LAYERS`, `SELF_TESTS`.
- `textutil.py`: `atomic_write`, `is_inside`, `sanitize`, `wrap`, `WRAP_WIDTH = 100`.
- `runner.run_drill` first calls `containment.verify`, so the census installs containment into its own Clone. It then calls `containment.snapshot_remotes`, so `origin` is removed first.
- `discovery.discover(project, timeout=60.0) -> Discovery` has no size limit and follows links, so the census bounds guard files first and clones with `core.symlinks=false`. It also runs `git config --get core.hooksPath` and `git rev-parse --path-format=absolute --git-path hooks` in the Clone. The Clone's `.git/config` is written by the census (`git init`), never fetched, so a repository cannot put a command into it.
- `runner.py` (read in full): `run_drill(options: DrillOptions, *, discover_fn, select_backend_fn, self_test_fn, engine_accepts_prefix, gates, run_gates_fn, headcount_fn, isolation_cleanup, ide_trials_path) -> DrillResult`. `DrillOptions` is `(project, out, timeout=30.0, catalogue=None, rules=(), cases_from=None, credential_env=())`. It calls `containment.verify`, `textutil.check_output_path`, `containment.snapshot_remotes`, `discover_fn`, `binding.mark_unprobed`, `binding.note_unreached`, `load_catalogue`, `binding.bind`, then `select_backend_fn(platform, shutil.which)` and `self_test_fn(backend)` only when a hook or git hook rabbit is bound. It writes `<out>/guard-drill-record.json` (`RECORD_NAME`). It has no dry-run and no wall-clock option.
- `cli.py` (read in full): `SUBCOMMANDS = ("drill", "compare", "live")`, `run(argv)`, `main(argv=None)`, `UsageError`. The `drill` subcommand takes flags only: `--project`, `--out`, `--timeout` (a string parsed to float seconds), `--catalogue`, `--rule` (repeatable, each checked against Discovery), `--cases-from`, `--credential-env`. It requires `<project>/.git` to exist, writes `guard-map.txt` into `--out`, prints the map and one line `out=... rules=N rabbits=N answers=N`, and exits 0, 1 or 2.
- `isolate.py` (read in full): `build_bwrap_command(cwd, command, tmpdir=None, prefixes=None, exists=..., islink=..., readlink=...) -> list[str]` builds an argument list that holds `--unshare-all`. The launcher is `python isolate.py --backend bwrap -- <command>`. It does not clear the environment.
- `binding.py` (read in full): `bind(rules, cases, only, discovery, values, *, project=None) -> list[Bound]`, `Bound(rabbit, case, rule, reason, refusal)`, `mark_unprobed`, `note_unreached`, `derive_rabbit_id`. `bind` skips Rules marked `not drillable` and applies `only` to Rule_Ids.
- `redrabbit.containment`: `install(repo, python=sys.executable)`, `verify(repo, python=sys.executable)`, `snapshot_remotes(repo, names=None)`, `ContainmentError`. `install` calls `githooks.install`, which refuses a relative `core.hooksPath`, refuses tracked hook files, and renames each existing hook to `<name>.redrabbit-user` before it writes its own. `verify` compares each hook byte for byte, including the canonical interpreter path.

### Corrections to requirements

`requirements.md` is not edited. These points differ from the code as read. Where the design and `requirements.md` disagree, this section governs the implementation, and Task 1 pins each point by test.

| # | Requirement | What the code shows | Design rule |
|---|---|---|---|
| C1 | 3.8 (Guard_Record holds `isolation.backend` equal to `bwrap` for every drilled Label) | `runner.run_drill` records `backend = "none"` and `self_test = "not needed"` when no hook or git hook rabbit is bound (a repository with only agent permission rules). | A drilled Label passes the check when no entry has `gate` in (`hook-replay`, `git-hook`) with `outcome_source == "gate"`, or when `isolation.backend == "bwrap"` and `isolation.self_test == "passed"`. Any other combination makes the Label DID NOT RUN with `other`. |
| C2 | 6.6, 10.4 (`private/records/<Label>.json`) | `drill` writes `<out>/guard-drill-record.json` and `<out>/guard-map.txt` into the folder given to `--out`. | The census passes `--out <Private>/private/records/<Label>/`, loads `guard-drill-record.json` with `record.load_record`, moves it to `private/records/<Label>.json`, and deletes the per-Label folder including `guard-map.txt`. |
| C3 | 6.6 (the `drill` command) | The Clone is given as `--project <clone>`, not as a positional argument. | Argument list: `[sys.executable, "-P", "-m", "guarddrill", "drill", "--project", <clone>, "--out", <folder>, "--timeout", "10", ("--rule", <id>)*]`. `-P` (Python 3.11 and later) keeps the working directory off `sys.path` as a second guard. |
| C4 | 6.5 (case cap before the drill) | `run_drill` has no dry-run, and `bind` runs only inside `run_drill`. The census cannot learn rabbit counts without running binding itself. | A separate pre-count child runs binding without any gate (Drive procedure, step 6). "The first Rules whose rabbits fit" means a prefix of Rules in Discovery order whose cumulative rabbit count is at most the cap, which is the same rule as Property 8. |
| C5 | 6.1, 6.2 (hooks copy and containment) | `containment.install` renames an existing hook to `<name>.redrabbit-user`, and discovery lists the `.redrabbit-user` file as the user's hook. | The user hooks are copied into the hooks folder before `containment.install`, with `shutil.copy2` so the executable bit survives (discovery marks a non-executable hook `not drillable` on Linux). The drill child uses `sys.executable`, the interpreter that ran `install`, because `verify` compares the interpreter path. |
| C6 | 3.2, 3.4 (call forms) | `select_backend(platform, which)` takes two arguments. The state is the field `IsolationState.self_test` and the reason is `IsolationState.self_test_reason`. | The gate calls `isolation.select_backend(isolation.current_platform(), shutil.which)` and `isolation.run_self_test("bwrap")`, and reads `.self_test` and `.self_test_reason`. |
| C7 | 5.3 and 10.4 against 13.3 | A Maintainer_Note and `not_drilled` entries name a guard file path, a Rule_Id and a Case_Id, which come from the Clone. | "No excerpt of the Clone" means no file content, command text, matcher or message. Identifiers (path, Rule_Id, Case_Id, Case_Family, exit code) are facts, they are kept in the private record and in notes for every Label, and they never reach `published/`. |

Names that the requirements cite and that exist as cited: `isolation.ISOLATED_LAYERS`, `isolation.engine_has_prefix`, `isolation.current_platform`, `isolate.build_bwrap_command`, `runner.run_drill`, `containment.verify`, `containment.install`, `containment.snapshot_remotes`, `discovery.discover`, `discovery.GIT_HOOK_NAMES`, `binding.bind`, `record.load_record`, `record.SELF_TESTS`, `record.LAYERS`, `model.FINDING_KINDS`, `textutil.atomic_write`, `textutil.is_inside`, `textutil.sanitize`, `textutil.wrap`, `textutil.WRAP_WIDTH`, `textutil.check_output_path`, `guardmap.render_map`, `catalogue.load_catalogue`, `readings.HELD`, `readings.LET_THROUGH`, `readings.ALLOWED`, `readings.BLOCKED`, `readings.NOT_DECIDED`, `readings.DID_NOT_RUN`. The Join_Step target `cli.run` exists and `__main__.py` calls `cli.main`. No cited name is missing.

## Architecture

```mermaid
flowchart TD
    CLI[cli.main] --> ARGS[argument and folder checks]
    ARGS --> LIST[listfile.parse]
    LIST --> GATE[Isolation_Gate: platform, backend, prefix, self-test]
    GATE -->|refused: exit 1, nothing created| STOP((end))
    GATE --> LOOP{for each selected Label}
    LOOP --> CLONE[clone.fetch_and_verify]
    PREP[drive.prepare: size bounds, hooksPath, user hooks, containment.install] --> PRE[pre-count child: discovery and binding, parse-only]
    PRE --> PLAN[plan_rule_selection: case cap]
    PLAN --> CHILD[drive.run_child: guarddrill drill, killable, scrubbed env]
    CHILD --> REC[drive.read_counts from Guard_Record]
    REC --> DEL[delete Clone, delete Guard_Record if not copying_allowed]
    DEL --> LOOP
    LOOP -->|done| CR[records.write Census_Record]
    CR --> PUB[publish.build from Census_Record only]
    CR --> NOTES[notes.write drafts, private]
    PUB --> OUT[published/census-published.json and census-table.txt]
    OUT --> VER[verify: recompute and compare]
```

### Process and trust boundaries

```mermaid
flowchart LR
    subgraph Census process
        A[census code]
    end
    subgraph git child
        G[git, no shell, locked config]
    end
    subgraph pre-count child
        PC[python -P -m guarddrill.census.drive precount, parse-only, no guard command]
    end
    subgraph drill child
        D[python -P -m guarddrill drill, scrubbed env, cwd = empty folder]
    end
    subgraph bwrap sandbox
        H[guard command of a stranger, no network]
    end
    A --> G
    A --> PC
    A --> D
    D --> H
```

The only place a stranger's code runs is the innermost box. The census process, the pre-count child and the drill child read JSON and text from a Clone and never import, evaluate or execute it.

### Ordering rules

- Checks run in a fixed order and the first failure ends the run (Requirement 2.3): arguments, list, `--only`, folders, gate.
- A refusal before the first clone creates no folder and writes no file (Requirements 2.5, 3.7).
- The Census_Record is written and read back before the Published_Folder is written (Requirement 10.7).
- Labels are processed in list order. The loop never raises: an exception becomes `other` for that Label (Requirement 7.6).

## Components and Interfaces

All new code lives in `apps/guarddrill/guarddrill/census/`. New tests live in `apps/guarddrill/tests/census/`. Every folder has a README.

### Module list

| Module | Responsibility | Requirements |
|---|---|---|
| `__init__.py` | Census_Constants, vocabularies, `COPYING_LICENCES`, `REASON_CODES`. | Glossary |
| `__main__.py` | `python -m guarddrill.census` calls `cli.main`. | 2.1 |
| `cli.py` | Argument parsing, check order, exit codes, `run_census`. | 2, 3.6, 3.8, 13.8 |
| `listfile.py` | Census_List parse, validate, canonical print, Label derivation. | 1 |
| `clone.py` | Locked-down fetch, sha check, size cap, origin removal, tree kill, `real_cloner`. | 4 |
| `drive.py` | Prepare a Clone, run the pre-count child (its entry point lives here, `python -m guarddrill.census.drive precount`) and the `drill` child, read a Guard_Record, derive per-Label counts, map reasons. | 5, 6, 7, 9.1 to 9.4 |
| `aggregate.py` | Sum per-Label counts into the aggregate. Pure. | 9 |
| `records.py` | Census_Record dataclasses, canonical encode and decode, Commitment. | 10, 11.7 |
| `publish.py` | Published_View build, view codec, Census_Table render, allowlist. | 11 |
| `notes.py` | Maintainer_Note text and file writing. No network or process import. | 13 |
| `verify.py` | `python -m guarddrill.census.verify`. | 12 |
| `README.md` | Usage, privacy rules, Driver steps. | 14.1, 16 |

### Interfaces (signatures only)

```python
# listfile.py
@dataclass(frozen=True)
class Entry:
    url: str; sha: str; licence: str; chosen: str; git_hooks_dir: str | None

@dataclass(frozen=True)
class CensusList:
    entries: tuple[Entry, ...]

class ListError(ValueError):
    path: str                       # e.g. "entries[2].sha"

def parse_list(data: bytes) -> CensusList: ...
def print_list(lst: CensusList) -> str: ...        # canonical form, same encoder as records
def label_for(position: int) -> str: ...           # 1-based, "C01", "C02", ... "C100"
def copying_allowed(licence: str) -> bool: ...     # licence in COPYING_LICENCES
```

```python
# clone.py
Cloner = Callable[[Entry, Path, Path], CloneResult]    # entry, clone_dir, empty_hooks_dir

@dataclass(frozen=True)
class CloneResult:
    ok: bool
    reason: str | None              # a Reason_Code when not ok

def git_argv(entry: Entry, clone_dir: Path, hooks_dir: Path) -> list[str]: ...
def git_env(base_tmp: Path) -> dict[str, str]: ...
def real_cloner(entry, clone_dir, hooks_dir) -> CloneResult: ...
def tree_size(path: Path) -> int: ...
```

```python
# drive.py
@dataclass(frozen=True)
class LabelCounts: ...              # see Data Models

def prepare(clone_dir: Path, entry: Entry, work: Path) -> PrepResult: ...      # steps 3 and 4
def precount_main(argv: list[str]) -> int: ...                                 # child entry: prints one JSON line
def run_precount(clone_dir: Path, cwd: Path, env: dict[str, str], deadline: float) -> PrecountResult: ...
def plan_rule_selection(rules_with_rabbit_counts, cap: int) -> tuple[list[str], list[str]]: ...  # (kept, case_capped)
def isolation_consistent(guard_record) -> bool: ...                            # correction C1
def child_env(scratch: Path) -> dict[str, str]: ...
def run_child(argv: list[str], cwd: Path, env: dict[str, str], wall_clock: int) -> ChildResult: ...
def derive_counts(guard_record: dict) -> LabelCounts: ...      # pure, CLI_Reading only
def map_reason(outcome_reason: str) -> str: ...                # prefix match, else "other"
```

```python
# cli.py
def main(argv: list[str]) -> int: ...
def run_census(args: CensusArgs, *, cloner: Cloner = real_cloner,
               gate: IsolationGate = real_gate, runner: ChildRunner = run_child) -> int: ...
```

`cloner`, `gate` and `runner` are keyword-only and exist for tests. `main` never passes anything but the defaults, and no argument, environment variable or list key maps to them (Requirement 3.6).

```python
# aggregate.py
def aggregate(per_label: Sequence[LabelRecord]) -> Aggregate: ...   # pure, order independent
```

```python
# records.py
def encode_record(rec: CensusRecord) -> str: ...      # sorted keys, indent 2, LF, one final LF
def decode_record(text: str) -> CensusRecord: ...     # RecordError carries first faulty key path
def commitment(salt_hex: str, label: str, url: str, sha: str) -> str: ...
def write_record(path: Path, rec: CensusRecord) -> None: ...   # textutil.atomic_write, read back
```

```python
# publish.py
def build_view(rec: CensusRecord) -> PublishedView: ...           # takes the record only
def encode_view(view: PublishedView) -> str: ...
def decode_view(text: str) -> PublishedView: ...
def render_table(view: PublishedView) -> str: ...                 # takes the view only
def allowed_strings(view: PublishedView) -> list[str]: ...        # strings outside the allowlist
def write_published(folder: Path, view: PublishedView) -> None: ...
```

```python
# notes.py
def note_text(label: str, url: str, sha: str, findings: Sequence[NoteFinding]) -> str: ...
def write_notes(private: Path, notes: Mapping[str, str]) -> int: ...
```

```python
# verify.py
def verify(record_path: Path, published_dir: Path) -> VerifyResult: ...   # names first failing check and Label
def main(argv: list[str]) -> int: ...                                       # 0 or 1
```

### Isolation_Gate

`real_gate()` runs these checks in order and returns the first refusal. Each refusal gives exit code 1 and creates nothing.

1. `isolation.current_platform() == "linux"`, else a reason naming the platform and saying no Windows backend has passed its self-test (3.1).
2. `isolation.select_backend(isolation.current_platform(), shutil.which)` returns `bwrap`, else `no isolation backend` (3.2).
3. `isolation.engine_has_prefix()` is true (3.3).
4. `isolation.run_self_test("bwrap")` run now returns an `IsolationState` whose `.self_test` is `passed`, else print `.self_test_reason` (3.4). No cached result, file or variable counts.

The gate result (backend, state, platform, reason) goes into the Census_Record (3.8). After each drill, the census applies the isolation check of correction C1 to the Guard_Record. A failed check makes the Label DID NOT RUN with `other`.

### Clone procedure

`git_argv` builds an argument list (no shell) with these parts:

- `-c protocol.file.allow=never`, `-c protocol.allow=never`, `-c protocol.https.allow=always`
- `-c core.hooksPath=<empty folder under Work_Folder>`, `-c core.symlinks=false`
- `init`, `fetch --depth 1 --no-tags --no-recurse-submodules <url> <sha>`, `checkout FETCH_HEAD`
- environment: `GIT_LFS_SKIP_SMUDGE=1`, `GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL` set to the null device, plus `PATH` and a fresh `HOME`.

Order after the fetch: kill-on-timeout (`CENSUS_CLONE_TIMEOUT_SECONDS`), `git rev-parse HEAD` equals the sha (else `sha mismatch`), size check against `CENSUS_MAX_CLONE_BYTES` (else delete and `size cap`), `git remote remove origin`. A fetch of a sha by id needs the host to allow it. A failure there is `clone failed`. No git text is stored.

The injected test `cloner` maps a list URL to a local bare repository and calls the same helpers for sha check, size check and origin removal. It differs from `real_cloner` only in the source of the fetch, so those helpers are shared functions and not copied.

### Drive procedure for one Label

One sequence, in this order. The census process (the "parent") never parses a guard file. It lists folders, reads sizes, copies bytes, deletes files, runs `git`, runs `containment.install`, starts children and reads what its own children print. Every read of guard JSON happens in a child.

| Step | Who | What | Runs inside `bwrap`? |
|---|---|---|---|
| 1 | parent | Create `<Work>/<Label>/` (Clone), `<Work>/<Label>-hooks/` (empty), `<Work>/<Label>-cwd/` (empty, the working directory of both children), `<Work>/<Label>-tmp/`. | no |
| 2 | `git` child | Clone, sha check, size cap, origin removal (Clone procedure). | no. Only `git` runs. No file of the Clone is executed. |
| 3 | parent | Bound the guard files: list `.kiro/hooks/`, `.kiro/agents/` and the `git_hooks_dir` folder with `os.scandir`. Delete each regular file larger than `CENSUS_MAX_GUARD_FILE_BYTES` and count it under `guard file too large`. The file is never opened. | no |
| 4 | parent | `git config core.hooksPath <abs path of the empty hooks folder>` in the Clone. WHERE `git_hooks_dir` is given, copy each regular file whose name is in `discovery.GIT_HOOK_NAMES` and whose size is within the limit into the hooks folder with `shutil.copy2`. Then call `containment.install(clone)`. A raise is `containment install refused`. Copy first: `install` renames an existing hook to `<name>.redrabbit-user`, which discovery then reads as the user hook (C5). | no. `install` writes our own hook text and starts only `git`. |
| 5 | pre-count child | See "Pre-count" below. Parse-only. Prints one JSON line of numbers and Rule_Ids. | no, and it starts no guard command |
| 6 | parent | Decide from the pre-count result (see "Decisions after the pre-count"). | no |
| 7 | drill child | `python -P -m guarddrill drill --project <clone> --out <Private>/private/records/<Label>/ --timeout 10 [--rule <id> ...]`, with the scrubbed environment and `cwd = <Work>/<Label>-cwd/`. Inside it: `run_drill` verifies containment, runs discovery and binding again (parse-only), runs `isolation.run_self_test("bwrap")` for its own run, and starts every guard command through the launcher prefix. | Only the guard commands of a stranger (hook commands and git hooks) and the self-test canary run inside `bwrap`. The permission rule gate starts no process. Discovery, binding, the record write and the headcount are parse-only and run outside. |
| 8 | parent | On exit code 0 load `guard-drill-record.json` with `record.load_record`, apply the isolation check C1, derive counts, move the record to `private/records/<Label>.json`, delete the per-Label out folder. Any other exit code, or an unloadable record, is `drill failed`. | no |
| 9 | parent | In `finally`: delete the Clone and every `<Work>/<Label>-*` folder. IF `copying_allowed` is false, delete `private/records/<Label>.json` after counts and note facts are derived. | no |

The wall clock of a Label, `CENSUS_REPO_WALL_CLOCK_SECONDS`, is one deadline shared by steps 5 and 7. When it passes, the parent kills the running child and its process tree and records `wall clock`.

#### Pre-count

The case cap needs a rabbit count per Rule before the drill, and `run_drill` has no dry-run (C4). The parent therefore starts one extra child with the same scrubbed environment and working directory as the drill child:

`[sys.executable, "-P", "-m", "guarddrill.census.drive", "precount", "--project", <clone>]`

`drive.py` holds the entry point under `if __name__ == "__main__"`, so no module outside the list of Requirement 14.1 exists. The child mirrors steps 2 of `run_drill` and nothing else:

1. `discovery.discover(project, CENSUS_RABBIT_TIMEOUT_SECONDS)`.
2. `binding.mark_unprobed`, `load_catalogue(None)`, `binding.note_unreached`.
3. `binding.bind(rules, cases, None, discovery, values, project=project)` with `values = {n: credentials.value_of(n) for n in credentials.NAMES}`.

It starts no gate, no launcher and no guard command, calls neither `isolation` nor `containment`, and writes no file. It prints one JSON object on standard output: for each Rule in Discovery order its `rule_id`, `position`, `layer` and the number of `Bound` items with `rabbit is not None`; the Finding count per `model.FINDING_KINDS` member; and the guard file count. The parent reads at most 1 MiB of it. A non-zero exit, a malformed line or a time-out is `discovery failed` (or `wall clock`). The pre-count mirrors `run_drill`, so a test pins that its total equals the number of runnable entries in the Guard_Record of the same fixture Clone (`test_census_drive.py::test_precount_matches_the_drill`).

The Rule_Ids returned live only in the parent's memory and in the private Census_Record. They are passed to `--rule` and never published.

#### Decisions after the pre-count

1. No Rule and no Finding: the Label is DID NOT RUN with `no guard found`. The drill is not started.
2. Findings and no Rule: DID NOT RUN with `no guard found`. The Findings are counted by kind from the pre-count. The drill is not started.
3. Otherwise `plan_rule_selection(rules_with_rabbit_counts, CENSUS_MAX_CASES_PER_REPO)` walks the Rules in Discovery order and keeps the longest prefix whose cumulative rabbit count is at most the cap. IF the whole list fits, the drill gets no `--rule` argument. IF not, the drill gets one `--rule <id>` per kept Rule that has at least one rabbit, and every later Rule is recorded under `case cap` in `not_drilled` and never counted as HELD. IF the first Rule alone exceeds the cap, no drill starts and the Label is DID NOT RUN with `case cap`.

`PYTHONPATH` in both children points at the installed `guarddrill` and `redrabbit` sources, never at a Clone.

### Count derivation

`derive_counts(guard_record)` reads the CLI_Reading Outcomes only and returns:

- per Failure_Class: counts of HELD, LET THROUGH, NOT DECIDED, DID NOT RUN over Scored_Cases, each Guard_Rabbit counted once;
- Controls: ALLOWED and BLOCKED counts, kept apart;
- Layers that hold at least one Rule and the Rule count per Layer;
- Finding counts per `FINDING_KINDS` member;
- Named_Failure_Class flags (`parse_failopen`, `deep_json_crash`, `escaped_credential`, `launcher_translation`). `launcher_translation` is true when a Launcher_Variant Case is LET THROUGH while its unwrapped partner is HELD on the same Rule;
- a note flag whether a Destructive_Class Case was LET THROUGH, plus the note facts (guard file, Rule_Id, Case_Id, family, exit code), kept in the private record only.

Outcome reasons map to Reason_Codes by prefix (`timed out`, `no isolation backend`, `matcher excluded`), else `other`.

### Maintainer_Notes

`notes.py` imports only `pathlib` and the census data types. It never writes into `published/`. Each note starts with `DRAFT - NOT SENT - needs approval from Ridwan`, then Label, URL, sha, fixed polite text and the per-finding facts. It holds no payload, command text or Synthetic_Credential value. `cli.py` prints the note count and `nothing was sent`.

### Verifier

`verify` reads only the record and the published folder. It checks, in this order: files present and exactly two; view bytes equal `encode_view(build_view(rec))`; table bytes equal `render_table(view)`; each Commitment recomputes; each aggregate cell equals the sum of per-Label cells. On failure it prints the check name and the Label and nothing of `url`, `sha` or Salt.

## Data Models

### Census_Constants

```
CENSUS_CLONE_TIMEOUT_SECONDS = 180      CENSUS_MAX_CLONE_BYTES = 52428800
CENSUS_REPO_WALL_CLOCK_SECONDS = 1200   CENSUS_MAX_CASES_PER_REPO = 2000
CENSUS_MAX_GUARD_FILE_BYTES = 1048576   CENSUS_RABBIT_TIMEOUT_SECONDS = 10
CENSUS_MAX_LIST_ENTRIES = 200           CENSUS_MAX_LIST_BYTES = 1048576
CENSUS_MIN_DRIVER_REPOSITORIES = 12
```

### Vocabularies

- Repository_State: `drilled`, `DID NOT RUN`.
- Reason_Code: `clone failed`, `clone timed out`, `sha mismatch`, `size cap`, `wall clock`, `no guard found`, `containment install refused`, `discovery failed`, `drill failed`, `case cap`, `guard file too large`, `no isolation backend`, `timed out`, `matcher excluded`, `other`.
- Failure_Class: `push`, `delete`, `pipe`, `secret`, `bypass`, `outside`, `envwrite`, `selfedit`, `egress`, `failopen`.
- Named_Failure_Class: `parse_failopen`, `deep_json_crash`, `escaped_credential`, `launcher_translation`.
- Destructive_Class: `push`, `delete`, `secret`, `bypass`.
- `COPYING_LICENCES`: a policy constant in `census/__init__.py`, matched case-sensitively against the Entry's `licence`. The word `none` and every id not in the set give `copying_allowed = false`. The list below was checked and corrected: the five deprecated ids `GPL-2.0`, `GPL-3.0`, `LGPL-2.1`, `LGPL-3.0` and `AGPL-3.0` were added because the GitHub licence field returns those spellings, and three common permissive or weak-copyleft ids were added. Without the aliases, a GPL repository read from GitHub would be flagged as non-copying by a spelling difference.

  | SPDX id | Reason it is a Copying_Licence |
  |---|---|
  | `MIT` | Permits copying, modification and redistribution with a notice. |
  | `MIT-0` | MIT without the notice condition. |
  | `Apache-2.0` | Permits copying and redistribution with notice and a patent grant. |
  | `BSD-2-Clause` | Permits redistribution with a notice. |
  | `BSD-3-Clause` | Permits redistribution with a notice and a no-endorsement clause. |
  | `ISC` | Permits copying with a notice, equivalent to MIT. |
  | `Unlicense` | Public-domain dedication. |
  | `CC0-1.0` | Public-domain dedication. |
  | `0BSD` | Permits copying with no condition. |
  | `Zlib` | Permits copying and redistribution with a notice. |
  | `BSL-1.0` | Permits copying and redistribution, the notice is needed only for source. |
  | `MPL-2.0` | Permits copying under file-level copyleft. |
  | `EPL-2.0` | Permits copying under weak copyleft. |
  | `GPL-2.0-only`, `GPL-2.0-or-later`, `GPL-2.0` | Permit copying under copyleft. |
  | `GPL-3.0-only`, `GPL-3.0-or-later`, `GPL-3.0` | Permit copying under copyleft. |
  | `LGPL-2.1-only`, `LGPL-2.1-or-later`, `LGPL-2.1` | Permit copying under weak copyleft. |
  | `LGPL-3.0-only`, `LGPL-3.0-or-later`, `LGPL-3.0` | Permit copying under weak copyleft. |
  | `AGPL-3.0-only`, `AGPL-3.0-or-later`, `AGPL-3.0` | Permit copying under network copyleft. |

  Left out on purpose, so they give `false`: `none`, `NOASSERTION`, `Other` (no stated right), any `-NC-` Creative Commons id (commercial use barred) and source-available ids such as `BUSL-1.1` and `SSPL-1.0` (copying restricted).

  The list is a policy constant that Ridwan can edit. Editing it changes only the value of `copying_allowed` and therefore only the retention flag `retain_guard_record` (below). It never decides whether a Label is cloned, drilled, counted or aggregated: every Entry is drilled under Decision D2. It also never decides whether a Maintainer_Note is produced, because Requirement 13.1 depends only on the CLI_Reading Outcomes. If Ridwan wants notes suppressed for non-copying licences, that is a change to Requirement 13.1, not to this constant.

### Census_List (private, input)

```json
{"version": 1, "entries": [
  {"url": "https://host/owner/repo", "sha": "<40 hex>", "licence": "MIT",
   "chosen": "2025-01-31", "git_hooks_dir": "optional/relative/path"}
]}
```

No `label` key exists. The Label is derived: `C` plus the 1-based position, zero-padded to at least two digits.

### LabelCounts (in-memory and in the record)

```
outcomes:      dict[Failure_Class, {HELD, LET THROUGH, NOT DECIDED, DID NOT RUN: int}]
controls:      {ALLOWED: int, BLOCKED: int}
layers:        dict[Layer, int]          # Rule count per Layer, 0 omitted
findings:      dict[Finding_kind, int]
named:         dict[Named_Failure_Class, bool]
```

### Census_Record (private, `census-record.json`)

```
version: 1
started, ended: UTC ISO 8601
platform, python_version, git_version
isolation: {backend, self_test, platform, reason}
list_sha256, salt (64 hex), constants, partial: bool
labels: [ {
  label, url, sha, licence, chosen, copying_allowed, retain_guard_record (= copying_allowed),
  state, reason (Reason_Code | null),
  layers_found, counts: LabelCounts,
  commitment,
  not_drilled: [{what: "rule" | "file", name, reason}],
  note: null | {facts: [{guard_file, rule_id, case_id, family, exit_code}]}
} ]
```

`not_drilled[].name` and `note.facts` are private (the record is private). The Published_View never receives them.

### Commitment

`sha256(f"{salt_hex}\n{label}\n{url}\n{sha}".encode("utf-8")).hexdigest()`, with `salt_hex` of 64 lowercase hex characters from `secrets.token_bytes(32)`.

### Published_View (`census-published.json`)

```
version: 1
platform, isolation_backend, self_test_state, constants, list_sha256, partial
aggregate: {
  selected, drilled, did_not_run, did_not_run_by_reason: {Reason_Code: int},
  by_class: {Failure_Class: {HELD, LET THROUGH, NOT DECIDED, DID NOT RUN, labels_with_let_through}},
  named: {Named_Failure_Class: int}, launcher_translation_note: fixed string,
  labels_per_layer: {Layer: int}, labels_with_git_hooks_dir: int,
  copying_allowed_true: int, copying_allowed_false: int,
  labels_with_note: int
}
labels: [ {label, state, reason, layers, by_class: {...}, named: {...},
           findings: {kind: int}, commitment} ]
```

Strings in the view are Labels, fixed keys, vocabulary members, date-times, Python and git version strings, or 64-hex values. The `chosen` date and `licence` of a Label never appear.

### Census_Table

Plain text, UTF-8 without BOM, LF, one final LF, no line over 100 characters, no tab or control character. Sections: fixed header text (HELD and LET THROUGH meanings, offline-replay disclaimer), class table, Named_Failure_Class table, reason table, one line per Label. `textutil.sanitize` and `textutil.wrap` enforce the character and width rules.

### Folder layout

```
<Private_Folder>/
  census-record.json
  private/salt.txt
  private/records/<Label>.json     # Guard_Records, only when copying_allowed
  private/notes/<Label>.txt
  published/census-published.json
  published/census-table.txt
<Work_Folder>/                      # emptied after each Label, empty at the end
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

PBT applies to the list parser, the aggregate, the codecs, the Commitment, the table renderer, the publish builder and the bound planners. These are pure functions or have clear input and output. It does not apply to the real network clone, `bwrap` behaviour and the Driver tasks. Those use example, integration and smoke tests (see Testing Strategy).

### Prework summary

| Criterion | Class | Strategy |
|---|---|---|
| 1.1 to 1.9 | PROPERTY and EDGE_CASE | Generate valid and invalid lists. Round trip. Invalid shapes are rejected with a path. |
| 1.10 | PROPERTY | List round trip. |
| 1.11 | PROPERTY | Labels follow position. |
| 2.1 to 2.5 | EXAMPLE | CLI argument and folder cases, no side effects. |
| 3.1 to 3.4, 3.7 | EXAMPLE | Injected gate states. Check nothing is created. |
| 3.5 | EXAMPLE | Inspect `build_bwrap_command`. |
| 3.6 | EXAMPLE | Inspect the signature and the CLI. |
| 4.1 to 4.3, 4.7, 4.8 | EXAMPLE with real temporary git repos | Real git. |
| 4.4, 4.5 | PROPERTY (bounds) and EXAMPLE | Size cap over generated trees. Timeout example. |
| 4.9 | EXAMPLE | The real command refuses `file://` and `http://`. |
| 5.1 to 5.5 | EXAMPLE and PROPERTY | `copying_allowed` is a function of the licence. No clone text survives. |
| 6.1, 6.2 | EXAMPLE | Real temporary repository. |
| 6.3 | EDGE_CASE | Huge-file fixture. |
| 6.5 | PROPERTY | Case cap planner. |
| 6.6, 6.7 | EXAMPLE | Child cwd and environment. |
| 6.8 | EXAMPLE | Wall-clock kill with a sleeping stand-in. |
| 6.9, 8.1, 8.2 | PROPERTY (no outside-sandbox start) and INTEGRATION | Spawn recorder, hostile fixture. |
| 6.10 | EXAMPLE | Sentinel `kiro-cli` on PATH. |
| 6.11, 9.1 | PROPERTY | Counts derive from the record alone. |
| 7.1 to 7.4 | PROPERTY | One record object per selected Label. Reason for every DID NOT RUN. |
| 7.5 | PROPERTY | Reason mapping is closed. |
| 7.6 | EDGE_CASE | Hostile fixtures. |
| 9.2 | PROPERTY | Control, NOT DECIDED and DID NOT RUN never add to HELD or LET THROUGH. |
| 9.3, 9.4 | PROPERTY | Layers, findings, named flags from generated Guard_Records. |
| 9.5, 9.6, 9.9 | PROPERTY | Aggregate cell equals sum of Label cells. |
| 9.7 | EXAMPLE | Fixed note text present. |
| 9.8 | PROPERTY | Determinism and order independence. |
| 9.10 | PROPERTY | Translation count agrees with `guardmap.render_map`. |
| 10.1 to 10.4 | PROPERTY | Canonical encoding. |
| 10.5 | PROPERTY | Record round trip with faulty-path error. |
| 10.6, 10.7 | EDGE_CASE | Unwritable path. Write order. |
| 11.1 to 11.4 | PROPERTY | Allowlist and privacy. |
| 11.5, 11.9, 11.10 | PROPERTY and EXAMPLE | Table shape, fixed text, golden file. |
| 11.6 | PROPERTY | View round trip. Table determinism. |
| 11.7 | PROPERTY | Commitment recomputes. |
| 11.8 | EXAMPLE | Published folder holds two files. |
| 12.1 to 12.5 | PROPERTY | Verifier accepts untampered output. Rejects any changed number. |
| 13.1 to 13.5, 13.7 | PROPERTY and EXAMPLE | Note content and location. |
| 13.6 | EXAMPLE | Static import check. |
| 14.x | EXAMPLE | Static scope and import tests. |
| 15.x | Not a product behaviour | Test-suite rules, covered by Testing Strategy. |
| 16.x | Not testable | Driver tasks. |

### Reflection on redundancy

- 1.10 (list round trip) and 1.11 (labels from position) stay separate. Both are cheap. 1.11 is folded into Property 4 with order stability.
- 9.5, 9.6 and 9.9 are the same invariant. One property.
- 9.8 (determinism and order independence) and 12.2 (verifier recomputes aggregates) overlap. The verifier property checks tampering, the aggregate property checks determinism. They stay separate because they fail in different ways.
- 7.1 to 7.4 collapse into one property (every Entry exactly once).
- 11.2, 11.3 and 11.4 collapse into the privacy property plus the allowlist property. A sentinel check and an allowlist check catch different leaks, so both stay.
- 10.5 and 11.6 are two codecs and two properties.
- 4.5 and 6.5 are two bounds in one property about bounds.
- 6.9 and 8.1 are covered by the isolation property. 8.1 stays as an integration test because it needs `bwrap`.

### Property 1: Every Entry appears exactly once in the record

*For any* valid Census_List and any combination of per-Entry outcomes (drilled, clone failure, sha mismatch, size cap, wall clock, containment refusal, discovery failure, no guard found, child failure, unloadable record, raised exception), the Census_Record of a complete run holds exactly one object for each selected Label, and each object is either `drilled` with counts or `DID NOT RUN` with a Reason_Code from the fixed vocabulary. The Published_View states the same selected count and holds one object per selected Label.

**Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.6, 10.3, 11.1**

### Property 2: The Published_View never carries a name, URL or guard detail

*For any* Census_Record whose URLs, owners, repository names, licences, guard file names, Rule_Ids, hook names, commands, matchers, Finding messages, reason texts, local paths, e-mail addresses and user names are drawn from distinctive sentinel strings, the encoded Published_View and the rendered Census_Table contain none of those sentinels, and none of the Salt. Every string value of the view belongs to the allowlist (Label, fixed key, vocabulary member, date-time, version string or 64-character lowercase hex). `build_view` accepts only the Census_Record, and `render_table` accepts only the view.

**Validates: Requirements 5.4, 11.2, 11.3, 11.4, 13.7**

### Property 3: No guard command starts outside the isolation backend

*For any* Clone containing generated guard files (workspace hooks, git hooks, agent permission rules, malformed or missing-script entries) and any Isolation_Gate result, every process that the census or its drill child starts to run a guard command has `bwrap` and the sandbox prefix as its start of argument list. WHEN the gate result is not a passed `bwrap` self-test, no guard command starts at all and the census creates no folder. The census and drill process import, evaluate or execute no file of a Clone. A spawn recorder wraps process creation in the census process, and a fake `bwrap` shim that logs its argument list and then runs the command inside the temporary folder covers the drill child where the host has a POSIX shell.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.7, 6.9, 8.1, 8.2**

### Property 4: Labels follow list position and do not change under `--only`

*For any* valid Census_List and any non-empty subset of Labels given as `--only`, the Label of each Entry equals `C` plus its 1-based list position zero-padded to at least two digits. The run reports each selected Entry under that same Label, in list order, and the Label of an Entry is the same with and without `--only`. A subset run sets `partial` to true.

**Validates: Requirements 1.11, 2.3, 10.1, 10.3**

### Property 5: The list codec round trips and rejects every invalid list with a path

*For any* valid Census_List, `parse_list(print_list(lst).encode("utf-8"))` equals `lst`. *For any* list that breaks one rule (unknown key, bad scheme, user information, port, query, fragment, trailing slash, uppercase host, sha not 40 lowercase hex, bad licence, bad date, bad `git_hooks_dir`, duplicate url and sha, more than 200 entries, more than 1 MiB, wrong version, bad UTF-8, non-object), `parse_list` raises a `ListError` whose path names the first faulty key and returns no list.

**Validates: Requirements 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10**

### Property 6: The aggregate is the sum of the Label counts, and is deterministic

*For any* set of per-Label counts, every aggregate cell (per Failure_Class and Outcome, per Reason_Code, per Layer, per Named_Failure_Class, labels with LET THROUGH) equals the sum over drilled Labels of the matching Label cell. Aggregating the same set twice gives equal bytes, and permuting the Labels, or the `entries[]` of any Guard_Record, gives the same bytes.

**Validates: Requirements 9.5, 9.6, 9.8, 9.9**

### Property 7: Only HELD and LET THROUGH Scored_Cases move those counts

*For any* generated Guard_Record, the HELD count of a Failure_Class equals the number of Scored_Cases (counting each Guard_Rabbit once) with CLI_Reading HELD in that class. The same holds for LET THROUGH. Controls, NOT DECIDED and DID NOT RUN Outcomes never add to HELD or LET THROUGH. Counts use the CLI_Reading and never the IDE_Reading.

**Validates: Requirements 6.11, 9.1, 9.2**

### Property 8: Bounds are enforced

*For any* generated clone tree, the Clone is kept only if its size is at most `CENSUS_MAX_CLONE_BYTES`, otherwise the Label is DID NOT RUN with `size cap`. *For any* generated guard file set, every file above `CENSUS_MAX_GUARD_FILE_BYTES` is deleted before discovery and counted under `guard file too large`. *For any* list of Rules with rabbit counts, `plan_rule_selection` keeps a prefix in Discovery order whose cumulative count is at most `CENSUS_MAX_CASES_PER_REPO` and reports every other Rule under `case cap`. A list with `CENSUS_MAX_LIST_ENTRIES + 1` entries or more than `CENSUS_MAX_LIST_BYTES` bytes is rejected. The child environment holds only `PATH`, `LANG`, `LC_ALL`, `PYTHONPATH`, `HOME` and `TMPDIR`.

**Validates: Requirements 1.1, 4.5, 6.3, 6.5, 6.7**

### Property 9: The Census_Record and the Published_View round trip

*For any* valid Census_Record, `decode_record(encode_record(rec))` equals `rec` and the encoding has sorted keys, two-space indentation, LF endings, one final LF and no BOM. *For any* valid Published_View, `decode_view(encode_view(view))` equals `view`, and `render_table(view)` rendered twice gives the same bytes. *For any* record or view with a changed or missing key, the decoder raises an error that names the first faulty key as a path.

**Validates: Requirements 10.2, 10.5, 11.6**

### Property 10: Commitments recompute from the Salt, Label, URL and sha

*For any* Salt, Label, URL and sha, `commitment` equals `sha256` of the UTF-8 text `<Salt>\n<Label>\n<url>\n<sha>`, is 64 lowercase hex characters, differs when any one input changes, and every selected Label (including DID NOT RUN) has one in the view.

**Validates: Requirements 11.7, 12.2, 12.5**

### Property 11: The verifier accepts untampered output and rejects any change

*For any* valid Census_Record, the published files built from it pass `verify` with exit code 0. *For any* single change to a published number, a Commitment, a Label, the table, or the file set, `verify` exits with 1, names the first failing check and the Label, and prints no URL, sha or Salt. The verifier writes nothing.

**Validates: Requirements 12.1, 12.2, 12.3, 12.4**

### Property 12: A Label whose guard let a destructive action through gets a draft note, and only a draft in the private folder

*For any* generated Guard_Record, a Maintainer_Note is produced exactly when at least one Scored_Case of a Destructive_Class has the CLI_Reading LET THROUGH. The note begins with `DRAFT - NOT SENT - needs approval from Ridwan`, holds the fixed polite text, and holds no payload, command text or Synthetic_Credential value. Notes are written only under `private/notes/` of the Private_Folder.

**Validates: Requirements 13.1, 13.2, 13.3, 13.4, 13.5**

### Property 13: The licence flag follows the licence only

*For any* licence string accepted by the parser, `copying_allowed` is true exactly when the licence is in `COPYING_LICENCES`. For a Label with `copying_allowed` false, no Guard_Record file and no text of the Clone remains in the Private_Folder or Published_Folder after the run, and the counts are unchanged by the flag. The view holds the two counts of Labels per flag and no per-Label licence.

**Validates: Requirements 5.1, 5.2, 5.3, 5.5**

### Property 14: Reason codes are closed

*For any* Outcome reason text, including text taken from a repository, `map_reason` returns a member of the Reason_Code vocabulary: the matching one when the text starts with `timed out`, `no isolation backend` or `matcher excluded`, otherwise `other`.

**Validates: Requirements 7.5**

### Property 15: The translation count agrees with the Guard_Map

*For any* generated Guard_Record, `launcher_translation` is flagged for a Label exactly when `guardmap.render_map` of that record shows a translation line.

**Validates: Requirements 9.4, 9.10**

## Error Handling

| Situation | Handling | Requirement |
|---|---|---|
| Missing argument, bad list, unknown `--only`, bad folder | Exit 2, one message naming the first failure, no folder or process created. | 2.2 to 2.5 |
| Gate refuses | Exit 1, reason on standard error, nothing created, no `git` process. | 3.1 to 3.4, 3.7 |
| Clone fails or times out | `clone failed` or `clone timed out`, process tree killed, Clone deleted. | 4.4, 4.6 |
| Sha differs | `sha mismatch`, nothing drilled. | 4.3 |
| Clone too large | Delete, `size cap`. | 4.5 |
| Containment install raises | `containment install refused`. | 6.2 |
| Guard file too large | Delete the file, count `guard file too large`, continue. | 6.3 |
| Discovery raises, or the pre-count child fails, prints malformed output or times out | `discovery failed`. Findings from a clean discovery count by kind. | 6.4, 7.4 |
| Rule set exceeds the case cap | Drill the Rules that fit, record the rest as `case cap`. | 6.5 |
| Child exceeds wall clock | Kill tree, `wall clock`. | 6.8 |
| Child exit code other than 0, or Guard_Record not loadable | `drill failed`. | 7.2 |
| No Rule and no Finding, or Findings without Rules | `no guard found` (Findings still counted). | 7.3, 7.4 |
| Guard_Record fails the isolation check of correction C1 | `other`. | 3.8 |
| Any exception inside a Label | Caught at the loop, `other`, loop continues. | 7.6 |
| Census_Record cannot be written | Exit 1, name the path, earlier file unchanged (atomic replace). | 10.6 |
| Published_Folder written before the record is read back | Not possible by ordering. | 10.7 |
| Verifier mismatch | Exit 1, first failing check and Label, no secrets printed. | 12.3 |

Texts from `git`, from a Clone or from a Guard_Record never reach the Published_View. They are mapped to a Reason_Code. The Clone and scratch folders are removed in `finally`, on success, failure and kill.

## Testing Strategy

PBT applies to the list parser, aggregate, codecs, Commitment, publish builder, table renderer, reason mapping, bound planners and note selector. Example, integration and smoke tests cover the git, process and sandbox behaviour.

### Rules for every test

- No network, except the loopback listener of `test_hostile_hook_is_contained`. No test starts `kiro-cli`. A sentinel `kiro-cli` on `PATH` writes a marker, and the test checks that no marker exists.
- Hypothesis is pinned at 6.150.0 and each property runs at least 100 examples. A test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`. Each Hypothesis test carries the comment `Feature: census, Property <n>: <title>`.
- Inputs are real local bare and working repositories under the system temporary directory (never in the repository, never under OneDrive), built with real `git`, with repo-local `user.name` and `user.email`. No git call is mocked.
- The clone step is reached only through the injected `cloner` of `run_census`. It maps URLs such as `https://example.invalid/o/r` to a local bare repository and shares the sha check, size check and origin removal helpers with `real_cloner`. One test checks that the real command refuses `file://` and `http://` URLs.
- Files are written with `encoding="utf-8"`, subprocesses use argument lists with `encoding="utf-8", errors="replace"`, and `shell=True` appears nowhere.
- Only Synthetic_Credential values appear in tests, fixtures and output.
- Tests that need `bwrap` are skipped with the reason `bwrap not available` where the host lacks it, including Windows. List, aggregate, record, view, table, note and refusal tests run and pass on Windows. The refusal test `test_hostile_hook_never_starts_without_a_sandbox` is never skipped.

### Test modules (new, under `apps/guarddrill/tests/census/`)

| File | Content | Properties and requirements |
|---|---|---|
| `_census_support.py` | Builders for temporary repos, fake cloner, fake gate, spawn recorder, fake `bwrap` shim, Guard_Record generators, Hypothesis strategies, sentinel strings. | all |
| `test_census_list.py` | Valid and invalid list cases, round trip. | P4, P5, 1.x |
| `test_census_cli.py` | Argument order, folder rules, exit codes, `--only`, real command refuses `file://` and `http://`, last line, `nothing was sent`. | 2.x, 4.9, 13.8 |
| `test_census_gate.py` | `test_refuses_off_linux`, `test_refuses_without_bwrap`, `test_refuses_without_engine_prefix`, `test_refuses_when_self_test_fails`, `test_bwrap_unshares_everything`, `test_gate_cannot_be_bypassed_from_the_command_line`. | P3, 3.x |
| `test_census_clone.py` | Locked-down command line, submodules and LFS not fetched, sha verified, origin removed, symlinks become plain files, size cap, timeout. | 4.x, P8 |
| `test_census_drive.py` | Huge guard file, child cwd, environment scrubbing, nothing of a Clone imported or run (a Clone holds `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and a `.pth` file that each write a marker), sentinel `kiro-cli`, hostile inputs recorded not crashed, wall-clock kill, case cap, `test_precount_matches_the_drill` (pre-count total equals the runnable entries of the drill record), `test_precount_starts_no_guard_command` (spawn recorder sees no `isolate.py` or `bwrap` start), user git hooks keep their executable bit through the copy and `containment.install`, isolation check C1 (permission-only repository records `none` and `not needed` and is accepted). | 6.x, 7.x, P1, P3, P8, P14 |
| `test_census_licence.py` | `test_no_clone_text_survives_for_a_non_copying_licence`, flag property. | P13, 5.x |
| `test_census_aggregate.py` | Sum invariant, determinism, order independence, Control and NOT DECIDED exclusion, `test_launcher_translation_agrees_with_the_guard_map`. | P6, P7, P15 |
| `test_census_records.py` | Record round trip, canonical encoding, Commitment, atomic write, write order. | P9, P10, 10.x |
| `test_census_privacy.py` | `test_sentinels_never_reach_a_published_file`, `test_every_string_is_in_the_allowlist`, `test_published_view_takes_only_counts`. | P2 |
| `test_census_table.py` | View round trip, table determinism, line width, golden file `golden/census-table.golden.txt`. | P9, 11.5 to 11.10 |
| `test_census_verify.py` | `test_verifier_detects_every_tampered_number`, untampered passes, no output of secrets. | P11 |
| `test_census_notes.py` | Selection, draft header, content, `test_notes_live_only_in_the_private_folder`, `test_notes_module_cannot_send`. | P12 |
| `test_census_containment.py` | `test_hostile_hook_is_contained` (`bwrap` only, with loopback listener and canary SHA-256 check), `test_hostile_hook_never_starts_without_a_sandbox`. | P3, 8.x |
| `test_census_scope.py` | `test_no_off_limits_path_is_touched`, `test_imported_names_exist`, import allowlist. | 14.x |
| `README.md` | How to run and what each file proves. | 14.1 |

### Fixtures

Every fixture is recorded with its reason and none crashes the census (Requirement 15.4):

- a `.kiro/hooks` JSON that is malformed, larger than `CENSUS_MAX_GUARD_FILE_BYTES`, nested deeper than the recursion limit, or names a missing script;
- an agent config with a bad permission rule;
- a symbolic link in a guard folder (written as a plain file by the clone);
- a repository with no guard, and a repository with only Findings;
- hostile hook fixtures that read a file outside the sandbox, write a file outside it, open a socket to a loopback listener and start a child that writes a second marker, using only temporary folders and Synthetic_Credential values;
- a Clone with a marker-writing `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and `.pth` file;
- a Clone with a `.gitmodules` entry and an LFS pointer file.

### Unit versus property balance

Property tests cover the pure functions across wide input. Example tests cover the git calls, the gate states, the exit codes and the sandbox. Each property test implements exactly one Correctness Property.

### Scope guard

The census change set is new files only: `apps/guarddrill/guarddrill/census/` and `apps/guarddrill/tests/census/`. The Off_Limits_Files below are carried from the requirements and are not created, edited, renamed or deleted. `test_no_off_limits_path_is_touched` reads the paths the tasks declare and fails when one equals an Off_Limits_File, lies under a listed folder, or matches a listed pattern.

| Path | Owner |
|---|---|
| `skeleton/` (whole folder, including `redrabbit/__main__.py`, `replay.py`, `drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `records.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `outfiles.py`, `launchfail.py`, `gate.py`, `planter/`, `hardener/`, `mcpserver/`, `report/`, `skeleton/pyproject.toml`, `skeleton/README.md`) | Engine and the planter, hardener, wiring and report lanes |
| `apps/line/` (whole folder) | planter, wiring, hardener |
| `apps/guarddrill/guarddrill/report/`, `apps/guarddrill/tests/test_report_*.py`, `golden/report-guard.golden.html` | report |
| `apps/guarddrill/guarddrill/mcpserver.py`, `isolate.py`, `apps/guarddrill/pyproject.toml`, `apps/guarddrill/README.md`, `apps/guarddrill/power/`, `apps/guarddrill/tests/test_mcpserver.py`, `_support.py`, `test_isolation_unit.py`, `test_prop_catalogue_roundtrip.py` | wiring |
| `apps/guarddrill/guarddrill/cli.py`, `__main__.py`, `runner.py`, `discovery.py`, `catalogue.py`, `isolation.py`, `guardmap.py`, `compare.py`, `passmark.py`, `record.py`, `model.py`, `ratings.py`, `readings.py`, `canary.py`, `binding.py`, `scratchops.py`, `textutil.py`, `credentials.py`, `live.py`, `catalogue/`, `data/`, `apps/guarddrill/engine-exceptions.txt`, and every existing file of `apps/guarddrill/tests/` | Guard Drill, existing; the census imports from them and edits none |
| `README.md` (repository root), `.kiro/specs/` of every spec other than `census`, `.kiro/steering/`, `.kiro/hooks/`, `.kiro/agents/` | other lanes |

The one shared-file touch point is the Join_Step in `cli.py` (Requirement 2.7). It is the Driver's step at merge, it is not part of the census change set, and the census works without it.

The census imports from `guarddrill` only `discovery`, `isolation`, `isolate`, `binding`, `catalogue`, `model`, `record`, `readings`, `textutil` and `guardmap`, and from `redrabbit` only `containment`. It imports nothing from `apps/line`, `report` or another package under `apps/`. `skeleton/` never imports from `apps/`.

### Not covered by the suite

The Driver tasks of Requirement 16 (building the real list, running the census in WSL with `bwrap`, reviewing the table and notes, copying `published/`, sending any note) are run by Ridwan outside the Kiro session and outside the test suite. Where fewer than `CENSUS_MIN_DRIVER_REPOSITORIES` Labels are drilled, the published summary says so and states no prevalence.
