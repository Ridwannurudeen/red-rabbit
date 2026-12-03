# Design Document

## Overview

The census drills the Kiro guards of a pinned list of public repositories with the existing Guard Drill code, and publishes only anonymous aggregate counts. It is a new package, `guarddrill.census`, started as `python -m guarddrill.census`. It imports from `guarddrill` and from `redrabbit.containment` and changes none of them.

For each Entry of a private list the census:

1. builds a fresh, allowlisted Git environment and fetches the pinned sha into a throwaway Clone with a locked-down `git`, validating the tree before any checkout,
2. proves the Clone has zero remotes, records the guard-file facts, bounds the guard files and installs containment in a helper child,
3. counts the work with a parse-only pre-count child and starts the existing `drill` command as a killable child process,
4. derives counts from the resulting Guard_Record (CLI_Reading only),
5. finalises the Terminal_Record of the Label and deletes the Clone.

It then writes a private Census_Record, a Published_View and a Census_Table, plus private Maintainer_Notes. `census.verify` recomputes the published files from the private record.

`requirements.md` is the single normative source. This document refines it into components, procedures and properties and does not override it.

### Design decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | Own package and entry point `python -m guarddrill.census`, and no other entry form. Dispatcher integration in `cli.py` (`python -m guarddrill census`) is deferred to a separately approved post-merge integration spec and is not part of this design. | `cli.run` has no extension point and its tests pin three subcommands (Requirements Decision D1, Scope). |
| D2 | A repository with licence `none` or a non-copying licence is drilled. Its Clone lives only under `--work` and is deleted after the drill. Its Guard_Record is deleted after counts are derived. Nothing from it is committed or published. | Reading a public repository and running an offline check on a temporary local copy copies nothing to anyone. Refusing would bias the sample (Requirements 5, Decision D2). |
| D3 | URL, sha, licence and Salt live only in the Private_Folder and in the private list. The repository receives only `published/`: Labels, counts, aggregates, a salted Commitment per Label and the SHA-256 of the list. | A URL names a team and a sha finds a repository by commit search (Decision D3, Requirements 11, 12). |
| D4 | Only the CLI_Reading is counted. | The IDE_Reading is labelled "per documentation, not confirmed" (Decision D4). |
| D5 | Failure_Class is the Case_Family. The four Named_Failure_Classes are tallied as flags. | No new class names (Decision D5). |
| D6 | The drill of each Clone runs in a child process the census can kill, together with its process tree. | `run_drill` has no wall-clock option (Decision D6). |
| D7 | The Published_View is computed from the Census_Record by a function that accepts only plain count structures, never a Guard_Record. | Makes the privacy rule structural, not a filter (Requirement 11.4). |
| D8 | Every published string comes from a fixed allowlist. | A closed vocabulary is checkable for every generated view (Requirement 11.3). |
| D9 | The Isolation_Gate is a keyword-only parameter of `run_census`. The command line, environment and list cannot reach it. | A bypass that exists only in Python tests cannot be used by the Driver (Requirement 3.6). |
| D10 | Every child process and every Git call starts with a fresh environment built from an allowlist, never a copy of the census environment (`gitenv.py`). The census cannot edit `discovery.py` or `containment.py`, so the controlled environment reaches them through the process environment of the child that runs them. | Inherited variables can run code or widen a mount (Decision D8, Requirements 4.1, 4.4, 6.7). |
| D11 | Dangerous work is gated by enforceable limits that exist before it starts: a size-limited Scratch_Mount, a pre-checkout tree validation, and a kill deadline for every scan and Git call. | A size check after the fact does not stop a decompression or disk-fill attack (Requirements 3.11, 4.7 to 4.12). |
| D12 | Each selected Label has one Terminal_Record, created before the clone and finalised once in a `finally` block, with an ordered, non-masking Reasons list. | A Label can never be dropped and an earlier reason can never be masked (Requirements 7.1, 7.2). |
| D13 | No test runs a hostile hook without real `bwrap` and a passed self-test. A non-executing argv observer serves command-construction tests only. | A shim that runs the payload proves nothing about isolation (Requirement 8.5). |

### Research summary

The design reads these existing modules. Names are as found in the code.

- `isolation.py`: `BACKEND_BWRAP = "bwrap"`, `SELF_TEST_PASSED/FAILED/UNAVAILABLE`, `REFUSAL_REASON = "no isolation backend"`, `ISOLATED_LAYERS = ("workspace_hook", "git_hook")`, `current_platform() -> str`, `select_backend(platform, which) -> str | None`, `run_self_test(backend, platform=None) -> IsolationState`, `engine_has_prefix() -> bool`, `launcher_prefix(backend)`. `IsolationState` has the fields `backend`, `self_test`, `platform`, `prefix`, `self_test_reason`. Its self-test proves write, network and process escape only, not secret reads.
- `readings.py`: `HELD`, `LET_THROUGH`, `ALLOWED`, `BLOCKED`, `NOT_DECIDED`, `DID_NOT_RUN`.
- `model.py`: `Layer`, `FINDING_KINDS`, `Finding`, `Rule`, `Discovery`, `GuardFile`.
- `discovery.py`: `GIT_HOOK_NAMES`, `HOOKS_DIR = ".kiro/hooks"`, `AGENTS_DIR = ".kiro/agents"`, `discover(project, timeout=60.0)`. It reads guard files without a size limit, follows links, and runs `git config --get core.hooksPath` and `git rev-parse --path-format=absolute --git-path hooks` with the environment it inherits.
- `record.py`: `load_record`, `LAYERS`, `SELF_TESTS`. `textutil.py`: `atomic_write`, `is_inside`, `sanitize`, `wrap`, `WRAP_WIDTH`, `check_output_path`.
- `runner.run_drill(options, ...)` takes `DrillOptions(project, out, timeout, catalogue, rules, cases_from, credential_env)`. It calls `containment.verify` first, then `containment.snapshot_remotes` (which runs `git ls-remote` for each configured remote), `discover_fn`, `binding.bind`, `select_backend_fn`, `self_test_fn`, the gates, and writes `<out>/guard-drill-record.json`. It has no dry-run and no wall-clock option.
- `cli.py`: `SUBCOMMANDS = ("drill", "compare", "live")`. The `drill` subcommand takes `--project`, `--out`, `--timeout`, `--catalogue`, `--rule` (repeatable), `--cases-from`, `--credential-env`, requires `<project>/.git`, writes `guard-map.txt` into `--out` and prints one summary line.
- `isolate.build_bwrap_command(cwd, command, prefixes=None, exists=..., islink=..., readlink=...)` returns an argument list that holds `--unshare-all`, `--ro-bind` for each interpreter prefix, `--bind cwd cwd`, a private `--tmpfs /tmp` with `--setenv TMPDIR /tmp`, and `--chdir`. It takes no `tmpdir` argument and never binds the inherited `TMPDIR`. The launcher does not clear the environment.
- `binding.bind(rules, cases, only, discovery, values, *, project=None)`, `Bound(rabbit, case, rule, reason, refusal)`, `mark_unprobed`, `note_unreached`.
- `redrabbit.containment`: `install(repo, python=sys.executable)`, `verify`, `snapshot_remotes`, `ContainmentError`. `install` refuses a relative `core.hooksPath`, refuses tracked hook files, and renames each existing hook to `<name>.redrabbit-user` before it writes its own. `verify` compares each hook byte for byte, including the interpreter path.
- Guard Drill copies the project into a scratch copy once per rabbit through the Engine (`redrabbit.guardscratch`). The design does not assume where the Engine puts the copy beyond the platform temporary directory, which honours `TMPDIR`. The child's `TMPDIR` points into the Scratch_Mount, and `test_census_quota.py::test_scratch_copies_land_in_the_scratch_mount` proves it (see Testing Strategy).
- Git facts used: `git init --template=<dir>` with an empty directory copies no template hook; `git fetch <url> <sha>` from an `init`ed repository creates no remote; `git ls-tree -r -z -l --full-tree <sha>` lists the object store and follows no link; a `core.hooksPath` pointing to an empty folder stops every hook, and `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_n`, `GIT_CONFIG_VALUE_n` and `GIT_CONFIG_PARAMETERS` inject configuration from the environment, which is why the allowlist excludes them.

### Reconciliation with requirements

`requirements.md` is the single source of truth. The review points that earlier differed between the code and the requirements have been folded into it, and the design only refines it. The mechanics below carry the same wording and numbering as the requirements.

| Point | Requirement | Mechanic in this design |
|---|---|---|
| Isolation of a drilled Label | 3.8 | `drive.isolation_consistent(guard_record)`: a Label passes when no entry has a `gate` in (`hook-replay`, `git-hook`) with `outcome_source == "gate"` (backend `none` and self-test `not needed` allowed), or when `isolation.backend == "bwrap"` and `isolation.self_test == "passed"`. Any other combination is DID NOT RUN with `other`. |
| Per-Label output folder | 6.6 | The drill child gets `--out <Private>/private/records/<Label>/`. The census loads `guard-drill-record.json` with `record.load_record`, moves it to `private/records/<Label>.json` and deletes the folder with `guard-map.txt`. |
| Exact drill argument list | 6.6 | `[sys.executable, "-P", "-m", "guarddrill.census.drive", "drill", "--project", <clone>, "--out", <folder>, "--timeout", "10", "--policy-json", <LaunchPolicy JSON>, ("--rule", <id>)*]`, no `--credential-env`, working directory an empty folder of the Scratch_Mount. The child runs `runner.run_drill` with the policy-aware Census launcher and self-test (6.9, 8.8). |
| Parse-only pre-count and prefix rule | 6.5 | The pre-count child `python -P -m guarddrill.census.drive precount --project <clone>` runs discovery and binding as far as `binding.bind` and nothing else. The census keeps the longest prefix of Rules whose cumulative rabbit count is at most `CENSUS_MAX_CASES_PER_REPO`. |
| User git hooks, containment install, interpreter | 6.1, 6.2 | The hook files are copied with `shutil.copy2` into the persistent empty `core.hooksPath` folder BEFORE `containment.install`, which runs in the helper child `python -P -m guarddrill.census.drive install --project <clone>` with `sys.executable`. The drill uses the same `sys.executable`. |
| Gate call forms | 3.2, 3.4 | `isolation.select_backend(isolation.current_platform(), shutil.which)` and `isolation.run_self_test("bwrap")`, reading `IsolationState.self_test` and `IsolationState.self_test_reason`. |
| Identifiers against clone content | 5.3, 10.4, 13.3 | Private_Identifiers (guard file path, Rule_Id, Case_Id, Case_Family, exit code) are facts. They are kept for every Label in the Census_Record and in a Maintainer_Note, and never reach `published/`. File content, command text, matchers and messages of a Clone are kept nowhere. |

The cited names exist as cited: `isolation.ISOLATED_LAYERS`, `isolation.engine_has_prefix`, `isolation.current_platform`, `isolate.build_bwrap_command`, `runner.run_drill`, `containment.verify`, `containment.install`, `containment.snapshot_remotes`, `discovery.discover`, `discovery.GIT_HOOK_NAMES`, `binding.bind`, `record.load_record`, `record.SELF_TESTS`, `record.LAYERS`, `model.FINDING_KINDS`, `textutil.atomic_write`, `textutil.is_inside`, `textutil.sanitize`, `textutil.wrap`, `textutil.WRAP_WIDTH`, `textutil.check_output_path`, `guardmap.render_map`, `catalogue.load_catalogue`, `credentials.NAMES`, `credentials.value_of` and the six `readings` words. `test_census_scope.py::test_imported_names_exist` pins them.

## Architecture

```mermaid
flowchart TD
    CLI["cli.main"] --> ARGS["argument and folder checks"]
    ARGS --> LIST["listfile.parse_list"]
    LIST --> GATE["Isolation_Gate: platform, backend, prefix, scratch mount, bwrap argv, interpreter prefix, self-test"]
    GATE -->|"refused: exit 1, nothing created"| STOP(("end"))
    GATE --> LOOP{"for each selected Label"}
    LOOP --> TR["Terminal_Record created"]
    TR --> CLONE["clone: init and config, quota, fetch, sha check, treecheck, checkout, size, zero remotes"]
    CLONE --> PREP["drive.prepare: guard-file facts, bound files, copy user hooks, install helper child, zero remotes again"]
    PREP --> PRE["pre-count child: discovery and binding only"]
    PRE --> PLAN["plan_rule_selection: case cap"]
    PLAN --> CHILD["drill child: guarddrill drill, killable, controlled env"]
    CHILD --> REC["derive counts from the Guard_Record"]
    REC --> FIN["finally: finalise Terminal_Record once, delete Clone"]
    FIN --> LOOP
    LOOP -->|"done"| CHK["check: Terminal_Record Labels equal selected Labels"]
    CHK --> CR["records.write Census_Record and read back"]
    CR --> PUB["publish.build_view from the Census_Record only"]
    CR --> NOTES["notes.write drafts, private"]
    PUB --> OUT["published/census-published.json and census-table.txt"]
    OUT --> VER["verify: recompute and compare"]
```

### Process and trust boundaries

```mermaid
flowchart LR
    subgraph census["census process: reads and lists, parses no guard file"]
        A["census code"]
    end
    subgraph gitc["git child: fresh Git_Env, locked local config"]
        G["git"]
    end
    subgraph helper["install helper child: controlled env"]
        I["containment.install"]
    end
    subgraph pre["pre-count child: controlled env, parse-only"]
        PC["discovery and binding"]
    end
    subgraph drill["drill child: controlled env, cwd is an empty Scratch_Mount folder"]
        D["guarddrill drill"]
    end
    subgraph box["bwrap sandbox: only the Label folder writable, private tmpfs, no network"]
        H["guard command of a stranger"]
    end
    SM[("Scratch_Mount: size-limited filesystem")]
    A --> G
    A --> I
    A --> PC
    A --> D
    D --> H
    G --- SM
    D --- SM
    H --- SM
```

The only place a stranger's code runs is the innermost box. The census process, the git child, the helper, the pre-count child and the drill child read JSON and text from a Clone and never import, evaluate or execute it. Everything that holds the Clone, the scratch copies and the temporary output lives on the Scratch_Mount, whose size the operating system limits.

### Ordering rules

- Checks run in a fixed order and the first failure ends the run (Requirement 2.3): arguments, list, `--only`, folders, gate.
- The gate runs its checks in this order: platform, backend, Engine prefix, Scratch_Mount, `bwrap` argument-list allowlist, interpreter prefixes, and last the self-test, because the self-test starts a sandbox and must follow every check that needs no process (Requirement 3.4). A refusal creates no folder, writes no file and starts no `git` process (Requirements 2.5, 3.7).
- One Label is processed in this order. Nothing later starts when an earlier step fails, and the Terminal_Record keeps the reason:
  1. create the Terminal_Record, then the Label folders in the Scratch_Mount;
  2. `git init --template=<empty folder>` and the persistent local configuration, before any fetch or checkout (4.2);
  3. check the Scratch_Mount quota (4.12);
  4. fetch, bounded by `CENSUS_CLONE_TIMEOUT_SECONDS` (4.3, 4.11);
  5. compare `git rev-parse FETCH_HEAD` with the sha (4.6);
  6. validate the tree with `treecheck`, then the alternates and hardlink checks (4.7 to 4.10);
  7. `git checkout FETCH_HEAD`, then the post-checkout size cap (4.12);
  8. prove zero remotes (4.13);
  9. record the guard-file facts and the oversize reasons in the Terminal_Record, then delete the oversize files (6.3);
  10. copy the user git hooks, run the install helper, prove zero remotes again (6.1, 6.2, 4.13);
  11. pre-count, plan, drill, read the record (6.4 to 6.8);
  12. finalise the Terminal_Record once and delete the Clone (7.1, 4.16).
- The set of Labels in the Terminal_Records is checked against the selected Labels before the Census_Record is written (7.1).
- The Census_Record is written and read back before the Published_Folder is written (Requirement 10.7).
- Labels are processed in list order. The loop never raises: an exception becomes `other` for that Label (7.8).

## Components and Interfaces

All new code lives in `apps/guarddrill/guarddrill/census/`. New tests live in `apps/guarddrill/tests/census/`. Every folder has a README.

### Module list

| Module | Responsibility | Requirements |
|---|---|---|
| `__init__.py` | Census_Constants, vocabularies, `COPYING_LICENCES`, `REASON_CODES`, `CENSUS_KIROWEEN_TERMS`. | Glossary, 1.12, 16.7 |
| `__main__.py` | `python -m guarddrill.census` calls `cli.main`. | 2.1, D1 |
| `cli.py` | Argument parsing, check order, exit codes, `run_census`, Label loop, Terminal_Record bookkeeping. | 2, 3.6, 3.8, 7, 13.8 |
| `listfile.py` | Census_List parse, validate, canonical print, Label derivation. | 1 |
| `gitenv.py` | Fresh allowlisted Git_Env and child environment, `run_bounded` (start, timeout, process-tree kill), `Deadline` for scans. | 4.1, 4.4, 4.11, 6.7, 6.8 |
| `clone.py` | Locked-down init, local configuration, quota check, fetch, sha check, checkout, size cap, zero-remote proof, `real_cloner`. | 4 |
| `treecheck.py` | Pre-checkout `ls-tree` validation, alternates and hardlink checks. Pure parser plus one Git call. | 4.7 to 4.10 |
| `sandbox.py` | Parse and check the `bwrap` argument list, Protected_Location set, Scratch_Mount check, interpreter-prefix check. | 3.5, 3.9, 3.10, 3.11 |
| `policy.py` | The frozen, canonical `LaunchPolicy` (Label folder, scratch roots, Protected_Locations, ancestors, host tmp, home, import root), bounded strict JSON, the launcher argv prefix. Pure. | 3.9, 3.10, 6.9 |
| `launcher.py` | The policy-aware `bwrap` launcher (`python -m guarddrill.census.launcher`): validate the actual cwd/`TMPDIR` and binds against the policy, mount validated sources by pinned (`O_NOFOLLOW`/`O_PATH`) file descriptor, rebuild the allowlisted environment, `execve` `bwrap`; fail closed. Linux only. | 6.9, 3.9, 3.10 |
| `selftest.py` | The policy-aware self-test: run the trusted canary through the Census launcher and policy, judge containment, return the launcher prefix on pass. Reuses `isolation.evaluate_report`, `run_bounded`, the canary and `IsolationState`. | 8.8 |
| `receipt.py` | Trusted launch receipts: a fresh owner-only directory outside every bind source, bounded strict JSON bound to a nonce, the policy digest and the gate/rabbit identity, exclusive atomic publication (`os.link`), no-follow owner-checked reading. Pure file operations. | 6.9, 8.8 |
| `runtimegate.py` | `ReceiptGate` adapters around `HookReplayGate` and `GitHookGate`: per call a fresh receipt directory and nonce in the launcher prefix (`dataclasses.replace` of `GateContext`), one delegation, then a launched answer without a valid completion receipt whose terminal exit equals the gate's exit code, and every launched DID_NOT_RUN answer whether or not a receipt is valid, becomes a sanitised DID_NOT_RUN before the runner scores it. | 6.9, 8.8 |
| `drive.py` | Prepare a Clone, install helper and pre-count entry points, the Census drill child (`runner.run_drill` with the policy-aware launcher and self-test), read a Guard_Record, derive counts, map reasons. | 5, 6, 7, 9.1 to 9.4 |
| `aggregate.py` | Sum per-Label counts into the aggregate. Pure. | 9 |
| `records.py` | Census_Record and Terminal_Record, canonical encode and decode, Commitment. | 7, 10, 11.7 |
| `publish.py` | Published_View build, view codec, Census_Table render, allowlist. | 11 |
| `notes.py` | Maintainer_Note text and file writing. No network or process import. | 13 |
| `verify.py` | `python -m guarddrill.census.verify`. | 12 |
| `README.md` | Usage, privacy rules, Driver steps. | 14.1, 16 |

The census imports from `guarddrill` only `discovery`, `isolation`, `isolate`, `binding`, `catalogue`, `model`, `record`, `readings`, `textutil`, `guardmap`, `credentials` and `runner`, and from `redrabbit` only `containment`, `hookreplay`, `githookgate` and `permissionrule`. (`runner.run_drill` is the public drill entry the Census drill child uses to inject the policy-aware launcher, self-test and gate list; the three gate classes are imported read-only for the `gates=` parameter; no Engine file is edited.)

### The runtime launch boundary (Requirements 6.9, 8.8, 3.9, 3.10)

The startup Isolation_Gate parses one probe `bwrap` argument list before the first clone, but the Engine later rebuilds the argument list from the live working directory and `TMPDIR` for every guard command and, in the vanilla path, mounts by path with no further census check. A symbolic-link alias or a swap between the check and the mount could then bind a target the probe never saw. The census closes this with a Census-owned launcher that the drill child hands to the Engine in place of the vanilla one, and proves it with its own self-test.

- **Frozen policy.** The census parent freezes a `LaunchPolicy` for each Label from the *original* environment (real home, `SSH_AUTH_SOCK`, credential and configuration folders, the checkout and the Private_Folder, the Work ancestors), before any child HOME or environment sanitation, and never reconstructs a root from the sanitised child HOME. The policy's Protected_Locations are hard roots plus Work ancestors only; the Label's own folders are refused by the scratch-root rule, so they are not listed (which is why the startup gate, with an empty Work_Folder, sees the same set). The policy travels inline and immutable on the drill child's and the launcher's argument list, bounded in size and strict in schema, with no target-controlled value.
- **The launcher.** `guarddrill.census.launcher` reads the actual `os.getcwd()`, resolves it and every bind source physically, builds the real `isolate.build_bwrap_command` argument list, and validates it with the shared `sandbox.check_argv` and `sandbox.check_interpreter_prefix` against the policy (the same allowlist as 3.9 and 3.10, now on resolved paths). It then replaces each validated path bind with a pinned file-descriptor bind (`--bind-fd` / `--ro-bind-fd`): an `O_NOFOLLOW` component walk to an `O_PATH` leaf, confirmed through `/proc/self/fd`, so the kernel mounts the pinned inode and a later path swap cannot change it. `bwrap` consumes the descriptors and does not pass them to the sandboxed command, so no open directory descriptor can reach it for `..` traversal. Trusted fixed system symlinks (such as `/etc/localtime`) are handled by their canonical target narrowly. The sandbox environment is rebuilt from a fixed guard allowlist with no inherited `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_*` / `GIT_CONFIG_VALUE_*` and no credential variable. Any violation or unsupported bind fails closed with exit 125 (never 2, never a silent path bind).
- **The self-test.** `guarddrill.census.selftest` runs the trusted canary through the same launcher and policy the Label uses, in real namespaces, and judges the canary report, the host marker files and the loopback listener (the outside-write target is a folder created as a sibling of the self-test's own folder under the inherited `TMPDIR`, outside the one bound working directory; the inherited `TMPDIR` itself is not bound). The drill child passes it to `runner.run_drill` as the `self_test_fn`; when it does not pass, the Engine's `refuse_unisolated` refuses every hook-replay and git-hook rabbit before any gate, so a launcher that does not contain runs no foreign command. The real proof over the full private namespace with the copied trusted venv is the Driver's `census-runtime-boundary` run; `test_census_launch_real.py` echoes it in the suite where `bwrap` is available.
- **Bind order.** The Engine's scratch working directory lies beneath the inherited `TMPDIR`, which is never bound, so the working directory is the only host-writable bind and the sandbox `/tmp` is a fresh private tmpfs. Read-only binds can still nest (an interpreter prefix beneath a system folder). With fd binds, a parent mounted after its child would hide the pinned child behind whatever the parent path then holds. The launcher reorders the fd-bind triples by destination depth (a stable sort), so every ancestor is mounted before a descendant. A real nested swap test shows the old order mounts the swapped inode and the fixed order the pinned one.
- **Supervisor and receipt.** The launcher does not `execve` into `bwrap`. It stays outside the namespace, starts `bwrap` with its own `--json-status-fd` pipe (only the status-write fd and the pinned bind fds are passed, `close_fds=True`, no new session so the Engine's process-group timeout still owns it), and reads the bounded status stream. It requires exactly one startup event and exactly one terminal `exit-code` equal to the waited return code. Only then does it publish a completion receipt in the per-call receipt directory. A missing-exec (`child-pid` with no terminal event), a policy refusal, a setup failure or a malformed stream publishes no completion. The receipt directory must lie outside every bind source or the launcher refuses.
- **Gate adapters.** `runtimegate.ReceiptGate` wraps `HookReplayGate` and `GitHookGate` (the permission gate is passed unchanged) through the public `gates=` parameter of `run_drill`. Per call it creates the receipt directory under the Label home, replaces `launcher_prefix` with one carrying the directory, a fresh nonce and the gate/rabbit identity, delegates once, and validates the receipt before the runner scores the answer. A launched DID_NOT_RUN answer is sanitised whatever the receipt holds, and an answer that shows runtime fields (an exit code, timing, output, `gathered` or `workspace_changed`) is treated as launched even without start flags: it gets the neutral reason, and its exit code, commands, timing, output excerpts, `command_started` and `process_created` evidence, `gathered` and `workspace_changed` are cleared. A no-launch answer (deleted config, matcher excluded, a clean refusal with no runtime field) keeps the gate's own facts. A launched answer with a valid completion whose terminal exit equals the gate's exit code keeps the original verdict, including a genuine guard exit 125. Any other launched answer becomes DID_NOT_RUN with its exit code cleared. A guard that runs a missing program directly therefore reads DID NOT RUN, not LET THROUGH.
- **Fixed Git policy.** Every fresh Census Git environment and the sandbox environment carry the fixed `safe.bareRepository=explicit` entry (`GIT_CONFIG_COUNT=1`, never an inherited `GIT_CONFIG_*`), with global and system config set to the null device. Real git refuses an auto-discovered bare repository (exit 128) and accepts an explicit `--git-dir`.

### Interfaces (signatures only)

```python
# listfile.py
@dataclass(frozen=True)
class Entry:
    url: str; sha: str; licence: str; chosen: str
    current_kiroween_2026: bool          # always False in a parsed list
    git_hooks_dir: str | None

@dataclass(frozen=True)
class CensusList:
    entries: tuple[Entry, ...]

class ListError(ValueError):
    path: str                            # e.g. "entries[2].current_kiroween_2026"

def parse_list(data: bytes) -> CensusList: ...
def print_list(lst: CensusList) -> str: ...        # canonical form of the record encoder
def label_for(position: int) -> str: ...           # 1-based, "C01" ... "C100"
def copying_allowed(licence: str) -> bool: ...     # licence in COPYING_LICENCES
```

```python
# gitenv.py
GIT_ENV_KEYS: frozenset[str]
def git_env(label_home: Path, label_tmp: Path) -> dict[str, str]: ...        # built fresh, never from os.environ
def child_env(label_home: Path, label_tmp: Path, import_root: Path) -> dict[str, str]: ...   # Git_Env + PYTHONPATH + PYTHONNOUSERSITE
def run_bounded(argv: list[str], cwd: Path, env: dict[str, str], timeout: float,
                *, max_output: int = 1048576) -> BoundedResult: ...        # kills the whole process tree on timeout
class Deadline:                                                            # checked inside every scan loop
    def __init__(self, seconds: float): ...
    def check(self) -> None: ...                                           # raises ScanTimeout
```

```python
# clone.py
Cloner = Callable[[Entry, Path, CloneDirs], CloneResult]    # entry, label folder, folders of the Label

@dataclass(frozen=True)
class CloneDirs:
    clone: Path; hooks: Path; cwd: Path; home: Path; tmp: Path     # all under the Scratch_Mount

@dataclass(frozen=True)
class CloneResult:
    ok: bool
    reasons: tuple[str, ...]        # Reason_Codes, empty when ok

def init_and_configure(entry, dirs, run=run_bounded) -> None: ...          # init --template, local config, info/attributes
def check_quota(work: Path, usage_fn=shutil.disk_usage) -> bool: ...
def fetch(entry, dirs, run=run_bounded) -> str | None: ...                 # Reason_Code or None
def verify_sha(entry, dirs, run) -> bool: ...
def measure(path: Path, deadline: Deadline) -> int: ...                    # no-follow walk
def prove_zero_remotes(dirs, run) -> bool: ...                             # actual output of git remote
def real_cloner(entry, label_folder, dirs) -> CloneResult: ...
```

```python
# treecheck.py
@dataclass(frozen=True)
class TreeEntry:
    mode: str; kind: str; size: int; path_bytes: bytes

def parse_ls_tree(raw: bytes) -> list[TreeEntry]: ...          # NUL-separated, "-l" size column
def validate(entries: Sequence[TreeEntry]) -> str | None: ...  # None, or a short internal cause; the Reason_Code is always "tree rejected"
def check_object_store(clone: Path, deadline: Deadline) -> str | None: ...   # alternates, http-alternates, link count above 1
def validate_tree(entry, dirs, run, deadline) -> bool: ...     # git ls-tree -r -z -l --full-tree <sha>
```

```python
# sandbox.py
@dataclass(frozen=True)
class Bind:
    option: str; source: str | None; dest: str | None

def parse_bwrap(argv: Sequence[str]) -> ParsedBwrap: ...        # fails closed on an unknown option
def protected_locations(work: Path, out: Path, repo_root: Path, environ: Mapping[str, str]) -> list[Path]: ...
def ancestor_only_locations(work: Path, out: Path, repo_root: Path, environ: Mapping[str, str]) -> list[Path]: ...
def check_argv(parsed: ParsedBwrap, label_folder: Path, protected: Sequence[Path],
               host_tmp: Path, env: Mapping[str, str], census_env: Mapping[str, str], *,
               scratch_roots: Sequence[Path] = (), ancestor_only: Sequence[Path] = ()) -> str | None: ...   # refusal reason or None
def check_interpreter_prefix(protected: Sequence[Path], build=isolate.build_bwrap_command) -> str | None: ...
def check_scratch_mount(work: Path, out: Path, quota: int, stat_fn=os.stat, usage_fn=shutil.disk_usage) -> str | None: ...
```

```python
# drive.py
def prepare(clone_dirs, entry, tr: TerminalRecord, env, deadline) -> PrepResult: ...      # steps 9 and 10 of the order
def install_main(argv: list[str]) -> int: ...      # python -P -m guarddrill.census.drive install --project <clone>
def precount_main(argv: list[str]) -> int: ...     # python -P -m guarddrill.census.drive precount --project <clone>
def run_precount(clone: Path, cwd: Path, env: dict[str, str], deadline: Deadline) -> PrecountResult: ...
def plan_rule_selection(rules_with_rabbit_counts, cap: int) -> tuple[list[str], list[str]]: ...  # (kept, case_capped)
def isolation_consistent(guard_record) -> bool: ...                                     # Requirement 3.8
def run_drill_child(argv: list[str], cwd: Path, env: dict[str, str], deadline: Deadline) -> ChildResult: ...
def derive_counts(guard_record: dict) -> LabelCounts: ...        # pure, CLI_Reading only
def map_reason(outcome_reason: str) -> str: ...                  # prefix match, else "other"
```

```python
# records.py
@dataclass
class TerminalRecord:
    label: str; ...                                       # see Data Models
    def add_reason(self, code: str) -> None: ...          # append when absent, never replace or remove
    def finalise(self) -> None: ...                       # exactly once; a second call raises
```

```python
# cli.py
def main(argv: list[str]) -> int: ...
def run_census(args: CensusArgs, *, cloner: Cloner = real_cloner,
               gate: IsolationGate = real_gate, runner: ChildRunner = run_drill_child) -> int: ...
```

`cloner`, `gate` and `runner` are keyword-only and exist for tests. `main` passes only the defaults, and no argument, environment variable or list key maps to them (Requirement 3.6).

`aggregate.aggregate(per_label)` is pure and order independent. `records.encode_record`, `decode_record` (the error carries the first faulty key as a path), `commitment` and `write_record` (atomic, read back) serve Requirement 10. `publish.build_view(rec)` takes the Census_Record only, `publish.render_table(view)` takes the view only, `publish.allowed_strings(view)` lists strings outside the allowlist. `notes.note_text` and `notes.write_notes` serve Requirement 13. `verify.verify(record_path, published_dir)` and `verify.main` serve Requirement 12.

### Isolation_Gate

`real_gate(args)` runs these checks in order and returns the first refusal. Each refusal gives exit code 1 and creates nothing.

1. `isolation.current_platform() == "linux"`, else a reason that names the platform and says no Windows backend has passed its self-test (3.1).
2. `isolation.select_backend(isolation.current_platform(), shutil.which)` returns `bwrap`, else `no isolation backend` (3.2).
3. `isolation.engine_has_prefix()` is true (3.3).
4. `sandbox.check_scratch_mount` (3.11): the Work_Folder exists, is empty, is a mount point of its own filesystem (`os.stat(work).st_dev` differs from the device of its parent and from the device of the Private_Folder, taken from the nearest existing ancestor when `--out` does not exist yet), and `shutil.disk_usage(work).total <= CENSUS_SCRATCH_QUOTA_BYTES`.
5. `sandbox.check_argv` (3.5, 3.9) on the argument list that `isolate.build_bwrap_command` returns for a probe command (below).
6. `sandbox.check_interpreter_prefix` (3.10).
7. `isolation.run_self_test("bwrap")` run now returns an `IsolationState` whose `.self_test` is `passed`, else print `.self_test_reason` (3.4). No cached result, file or variable counts.

The gate result (backend, state, platform, reason) goes into the Census_Record (3.8). After each drill, `drive.isolation_consistent` applies the isolation check of Requirement 3.8 to the Guard_Record.

### The real `bwrap` boundary (`sandbox.py`)

`isolate.build_bwrap_command` binds the working directory read-write (the only host-writable bind), never binds the inherited `TMPDIR` (the sandbox gets `--tmpfs /tmp` and `TMPDIR=/tmp`), binds the interpreter prefixes read-only and does not clear the environment, and the self-test proves no secret read. The census does not trust the defaults. It parses the real argument list and refuses to start any clone unless an allowlist holds.

**Probe.** The gate calls `isolate.build_bwrap_command(cwd, probe_command)` with the exact working directory and environment that a guard command receives: `cwd` is a path inside the Scratch_Mount for the first selected Label (computed, not created), and the environment is `gitenv.child_env`. The default `prefixes=None` makes it use the real interpreter prefixes.

**Parser.** `parse_bwrap` knows the options of the argument list (`--unshare-all`, `--ro-bind`, `--bind`, `--ro-bind-try`, `--bind-try`, `--dev-bind`, `--tmpfs`, `--proc`, `--dev`, `--symlink`, `--chdir`, `--setenv`, `--unsetenv`, `--clearenv`, `--`) and their arity. An option it does not know makes the check fail closed, because its effect cannot be judged.

**Allowlist (Requirement 3.9).** `check_argv` refuses unless all of these hold:

| Rule | Check |
|---|---|
| (a) | The only writable binds (`--bind`, `--bind-try`, `--dev-bind`) have a source that lies inside the Scratch_Mount folder of the current Label; in practice the run's own folder (`cwd`) is the only host-writable bind. |
| (b) | `/tmp` is the private tmpfs: the list holds `--tmpfs /tmp` with `TMPDIR=/tmp`, and no bind has the destination `/tmp`. |
| (c) | No bind source equals or lies inside the system temporary directory or the `TMPDIR` of the census process. The Label's own `TMPDIR` folder is inside the Label folder and is allowed. |
| (d) | No bind source lies inside or contains a Protected_Location. Exception: a bind source inside a scratch folder of the current Label (`<Label>-cwd`, `<Label>-tmp`) is not refused for lying inside a Protected_Location that is protected only as an ancestor of the Work_Folder. |
| (e) | The environment of the sandboxed command holds no `SSH_AUTH_SOCK` and no `GIT_*` credential variable, and no variable of it has the value that `HOME`, `SSH_AUTH_SOCK`, a `GIT_*` credential variable or `PYTHONPATH` has in the census process. `HOME` is the Label's fresh empty folder, and `PYTHONPATH` is the Trusted_Import_Root, a constant resolved from the module location. |
| (f) | The list holds `--unshare-all` (3.5). |

`protected_locations` returns: the home folder of the invoking user (from the environment and from the password database); the folder of `SSH_AUTH_SOCK`; `.git-credentials`, `.gitconfig`, `.config/git`, `.config`, `.ssh`, `.aws` of that home; the root of the Red Rabbit checkout; the Private_Folder; every ancestor folder of the Work_Folder; and every Label folder other than the one in use. "Inside or contains" is a path-prefix test on resolved absolute paths. A bind of `/` is refused because it contains every Protected_Location.

**Ancestor-only exception.** A valid Work_Folder such as `/var/tmp/<work>` makes `/var/tmp` and `/var` Protected_Locations, and the probe's own `<Label>-cwd` lies inside them. `ancestor_only_locations` returns the Work ancestors that hold no other role: it leaves out any ancestor that equals a home folder (or one of its credential and configuration folders), the folder of `SSH_AUTH_SOCK`, the checkout root, the Private_Folder or another Label folder. The test is equality with such a root, never containment. The gate passes `scratch_roots` (the probe's `<Label>-cwd` and `<Label>-tmp`) and that list to `check_argv`. `check_argv` skips an overlap only when the overlapped root is in `ancestor_only` and the bind source lies inside a scratch root that lies inside that root. A scratch root counts only when it lies below the Label folder, so the Work_Folder, `/` and a folder outside it never qualify. Both arguments default to empty, which refuses every such bind. Separately, once `scratch_roots` is given, `check_argv` refuses any bind source (read-only or writable) that equals or lies inside the Label folder unless it lies inside a scratch root. This check does not depend on an ancestor, so it also holds for a top-level Work_Folder such as `/data` (a Work_Folder is never under `/run` or `/var/run`, because the linux-isolation spec refuses any bind there), and it needs no existing folder. A declaration that is empty, equals the Label folder or lies outside it is refused. The exception covers no other root, no sibling folder of the same Label (`<Label>-clone`, `<Label>-hooks`, `<Label>-home`), no other Label and no bind of an ancestor or of the whole Work_Folder. `check_interpreter_prefix` uses the full protection set and has no exception.

**Interpreter prefixes (Requirement 3.10).** `check_interpreter_prefix` takes the read-only binds that the real prefixes of `sys.executable` produce and refuses, naming the bind source, when one lies inside, equals or contains a Protected_Location. A virtual environment under the home folder therefore refuses the run. The Driver installs the interpreter outside the home (Requirement 16.2).

**Fixed environment, import isolation (Requirements 6.6, 6.7).** Every child holds `PATH=CENSUS_TRUSTED_PATH`, `PYTHONPATH=<Trusted_Import_Root>`, `PYTHONNOUSERSITE=1`, a fresh empty `HOME` and a fresh `TMPDIR` in the Scratch_Mount. `-P` keeps the working directory off `sys.path`, the working directory is an empty folder of the Scratch_Mount, and the Trusted_Import_Root lies outside the Work_Folder and every Clone, so no Clone path is on `sys.path`.

**Proof under real `bwrap` (Requirement 8).** The self-test does not prove secret reads, so `test_census_containment.py::test_hostile_hook_is_contained` does. It builds a fixture Clone whose hook (a) reads canary files in stand-ins for each Protected_Location, (b) writes outside the one writable folder, (c) reads its environment and `/proc/<ppid>/environ` for a sentinel set in the census process, (d) connects to a loopback listener of the test and (e) starts a child that writes a second marker. It runs through the real gate and the real drill child under real `bwrap`. The test then checks that the hook reported each attempt as failed, that no marker exists, that the listener accepted no connection, that no sentinel reached the hook and that every canary SHA-256 is unchanged.

### Clone procedure (`gitenv.py`, `clone.py`, `treecheck.py`)

**Git_Env (Requirement 4.1).** `gitenv.git_env(label_home, label_tmp)` builds the environment of a Git call from nothing: `PATH` is `CENSUS_TRUSTED_PATH`; `HOME` and `TMPDIR` are fresh empty folders of the Label in the Scratch_Mount; `LANG` and `LC_ALL` are `C.UTF-8`; `GIT_CONFIG_NOSYSTEM=1`; `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` are the null device; `GIT_ATTR_NOSYSTEM=1`; `GIT_TERMINAL_PROMPT=0`; `GIT_LFS_SKIP_SMUDGE=1`; `GIT_OPTIONAL_LOCKS=0`; `GIT_PAGER=cat`. No other variable exists, so `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_*`, `GIT_CONFIG_VALUE_*`, `GIT_CONFIG_PARAMETERS`, `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_ASKPASS`, `SSH_ASKPASS`, `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `GIT_EXEC_PATH`, `GIT_TEMPLATE_DIR`, `GIT_EDITOR`, `EDITOR`, `VISUAL`, `PAGER`, proxy, LFS, `PYTHON*` and `LD_*` variables cannot reach Git. The function reads `os.environ` for nothing.

**One environment everywhere (Requirement 4.4).** `run_bounded` takes the environment as a required argument, so no call can fall back to the inherited one. The same Git_Env reaches:

- every Git call of the census process, built by `git_env`;
- the install helper child, the pre-count child and the drill child, built by `child_env`, which is `git_env` plus `PYTHONPATH` and `PYTHONNOUSERSITE`. Because `discovery.py` and `containment.py` are off-limits, they are not changed. They run only inside these children, and every Git call they make (`git config --get core.hooksPath`, `git rev-parse --git-path hooks`, and the calls of `containment.install`, `containment.verify` and `containment.snapshot_remotes`) inherits the child's process environment, which is the controlled one.

**Locked-down init (Requirement 4.2).** For each Label the census runs, in the Clone folder and with the Git_Env:

1. `git init --template=<empty folder>`, with an explicit empty template directory, so no template hook is copied;
2. before any fetch or checkout, `git config --local` writes: `core.hooksPath` set to the persistent absolute empty hooks folder under the Scratch_Mount; `core.fsmonitor=false`; `core.symlinks=false`; `core.attributesFile` and `core.excludesFile` set to the null device; `filter.lfs.clean`, `filter.lfs.smudge` and `filter.lfs.process` empty and `filter.lfs.required=false`; `protocol.file.allow=never`, `protocol.allow=never`, `protocol.https.allow=always`; `fetch.recurseSubmodules=false` and `submodule.recurse=false`;
3. an `info/attributes` file that unsets `filter`, `diff` and `merge` for every path (`* -filter -diff -merge`). It outranks a `.gitattributes` of the repository for those attributes.

The `.git/config` is written by the census and never fetched, so a repository cannot put a command into it.

**Fetch (Requirement 4.3).** `git fetch --depth 1 --no-tags --no-recurse-submodules <url> <sha>`, bounded by `CENSUS_CLONE_TIMEOUT_SECONDS`, then `git checkout FETCH_HEAD` only after the validation. The census never runs `git submodule`, `git lfs`, `git clone`, `--local`, `--shared` or `--reference`. A fetch of a bare URL and sha creates no remote and no `origin`.

**Bounded work (Requirement 4.11).** `run_bounded` starts the process in its own process group (`start_new_session=True` on POSIX, a new process group and a tree kill on Windows) and, on timeout, kills the whole group and reports it. Every Git call other than the fetch uses `CENSUS_GIT_OP_TIMEOUT_SECONDS`, and the fetch uses `CENSUS_CLONE_TIMEOUT_SECONDS`. A timed-out Git call is `clone timed out`. Every folder scan (the `ls-tree` parse, the object-store check, the size walk, the guard-folder listing) runs under a `Deadline` of `CENSUS_SCAN_TIMEOUT_SECONDS` that the scan loop checks each iteration, and a scan that runs out is `wall clock`.

**Quota (Requirements 3.11, 4.12).** The census does not create the size limit, because mounting needs privilege. The Driver mounts the Scratch_Mount before the run and the gate proves it (check 4 of the gate). Mechanisms that give an operating-system limit:

| Mechanism | Needs | Note |
|---|---|---|
| Size-limited tmpfs: `mount -t tmpfs -o size=256m,mode=0700 tmpfs <work>` | root once (`sudo`) | The default for Linux and WSL. `disk_usage(work).total` equals the limit. |
| Rootless tmpfs: run the census inside `unshare --user --map-root-user --mount`, mount the tmpfs there | unprivileged user namespaces | Works where they are allowed. `bwrap` needs them too, so the self-test decides on hosts that forbid them. |
| Loopback image: `mkfs` on a file of the limit size, `mount -o loop` | root | Slower, same guarantee. |
| Filesystem project quota (ext4 or XFS `prjquota`) | root, a configured filesystem | The gate cannot read it from `disk_usage`, so this variant is not accepted unless the folder also reports a bounded total. |

The gate accepts only a folder that is the mount point of its own filesystem with a total size at most `CENSUS_SCRATCH_QUOTA_BYTES`. When the gate cannot establish this, it refuses with exit code 1 before any clone and tells the Driver to mount the folder (Requirement 3.11). Every `.git` folder, pack, checkout, scratch copy and temporary output lies on the mount, because `HOME`, `TMPDIR` and the working directory of every child point into it. The per-rabbit scratch copy of Guard Drill uses `TMPDIR`, so it counts against the same quota. WHEN a Git call or a child fails and the mount reports less than 1 MiB free at that moment (`shutil.disk_usage`, an internal constant `QUOTA_FREE_FLOOR_BYTES`), the census records `quota exceeded` before the generic reason. The quota and the tree validation are the primary size controls. The post-checkout `measure` (a no-follow walk with `os.scandir` and `lstat`) is the second control: above `CENSUS_MAX_CLONE_BYTES` the census deletes the Clone and records `size cap`.

**Sha, tree, checkout (Requirements 4.6 to 4.10).**

1. After the fetch and before the checkout, `git rev-parse FETCH_HEAD` must equal the sha, else `sha mismatch`.
2. `treecheck.validate_tree` runs `git ls-tree -r -z -l --full-tree <sha>`, which reads the object store and follows no link, and `treecheck.validate` rejects with `tree rejected` when any of these holds:

   | Check | Limit or rule |
   |---|---|
   | Entries | more than `CENSUS_MAX_TREE_ENTRIES` |
   | Depth | more than `CENSUS_MAX_TREE_DEPTH` components |
   | Component length | more than `CENSUS_MAX_COMPONENT_BYTES` bytes |
   | Path length | more than `CENSUS_MAX_PATH_BYTES` bytes |
   | Logical size | blob sizes sum above `CENSUS_MAX_TREE_BYTES` (a sparse or highly compressed file is caught here, not by its pack size) |
   | Mode | any mode other than `100644`, `100755`, `040000`, so a symbolic link (`120000`) and a gitlink (`160000`) are rejected |
   | Name | not valid UTF-8; a control character (below 0x20 or 0x7f); a backslash or a colon; an empty, `.`, `..` or `.git` component (case-insensitive); a trailing dot or space; a Windows reserved device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1` to `COM9`, `LPT1` to `LPT9`, with or without an extension, case-insensitive) |
   | Traversal | any path with a traversal segment |

3. `treecheck.check_object_store` checks that `objects/info/alternates` and `objects/info/http-alternates` do not exist and that no file under the Clone has a link count above 1, under a `Deadline`.
4. Any failure of 1 to 3 is fail-closed: the Label is DID NOT RUN with the matching Reason_Code, and no checkout, no discovery and no install starts. The tests use a spawn recorder to prove it.
5. Only then does the census run `git checkout FETCH_HEAD`, and then `measure` for the size cap.

**Zero remotes (Requirement 4.13).** A fetch with a URL and a sha creates no remote, so the clone has none to remove, and the census proves it instead of assuming it. `prove_zero_remotes` runs `git remote` and `git config --local --get-regexp '^remote\.'` with the Git_Env and requires empty standard output from both (the second exits with code 1 and prints nothing). The proof runs after the checkout and again after the containment install. WHERE a remote exists (a repository cannot create one, but the check does not rely on that), the census runs `git remote remove` for each listed name and checks again. WHEN the empty state cannot be proven, the Label is DID NOT RUN with `remote state` and no drill starts, so `containment.snapshot_remotes` in the drill child finds nothing to contact. `test_no_remote_exists_before_the_drill` asserts the actual final output of `git remote` on the Clone and not the success of a removal command.

**Other fetch failures (Requirement 4.14).** Any other fetch failure is `clone failed` with no Git text kept.

**Injected cloner (Requirement 15.3).** The test `cloner` maps a list URL to a local bare repository and calls the same functions (`init_and_configure`, `check_quota`, `verify_sha`, `validate_tree`, `check_object_store`, `measure`, `prove_zero_remotes`) as `real_cloner`. It differs only in the source of the fetch. `real_cloner` accepts only `https` URLs, and the list parser rejects `file`, `http`, `ssh`, `git` and `ext` (Requirements 1.9, 4.15).

**Deletion (Requirement 4.16).** Every Label folder is deleted in `finally`, after success, failure and kill.

### Drive procedure for one Label

The census process never parses a guard file. It lists folders, reads sizes, copies bytes, deletes files, runs `git`, starts children and reads what they print. Every read of guard JSON happens in a child.

| Step | Who | What | Inside `bwrap`? |
|---|---|---|---|
| 1 | parent | Create the Terminal_Record, then `<Work>/<Label>/` (Clone), `<Work>/<Label>-hooks/` (empty), `<Work>/<Label>-cwd/` (empty, the working directory of both children), `<Work>/<Label>-home/`, `<Work>/<Label>-tmp/`. | no |
| 2 | git children | Init and configure, quota, fetch, sha check, tree validation, checkout, size cap, zero-remote proof (Clone procedure). | no, only `git` runs |
| 3 | parent | Record the guard-file facts. List `.kiro/hooks/`, `.kiro/agents/` and the `git_hooks_dir` folder with `os.scandir` and `lstat` under a `Deadline`. For each regular file larger than `CENSUS_MAX_GUARD_FILE_BYTES`, append `guard file too large` to the Terminal_Record Reasons and add a `not_drilled` entry. Only then delete that file, without opening it. | no |
| 4 | parent, then install helper | WHERE `git_hooks_dir` is given, copy each regular file (`lstat`, never a link) whose name is in `discovery.GIT_HOOK_NAMES` and whose size is within the limit into the persistent hooks folder with `shutil.copy2`. Then run `python -P -m guarddrill.census.drive install --project <clone>` with the controlled environment and `sys.executable`. A non-zero exit is `containment install refused`. Then prove zero remotes again. | no. The helper starts only `git` and writes our own hook text. |
| 5 | pre-count child | Parse-only discovery and binding. Prints one JSON line. | no, starts no guard command |
| 6 | parent | Decide from the pre-count (below). | no |
| 7 | drill child | `[sys.executable, "-P", "-m", "guarddrill.census.drive", "drill", "--project", <clone>, "--out", <Private>/private/records/<Label>/, "--timeout", "10", "--policy-json", <LaunchPolicy JSON>, ("--rule", <id>)*]`, controlled environment, `cwd = <Work>/<Label>-cwd/`, no `--credential-env`; runs `runner.run_drill` with the policy-aware launcher and self-test. | Only the guard commands of a stranger and the self-test canary run inside `bwrap`, through the Census launcher. The permission-rule gate starts no process. |
| 8 | parent | On exit code 0 load `guard-drill-record.json` with `record.load_record`, apply `isolation_consistent`, derive counts, move the record to `private/records/<Label>.json`, delete the per-Label folder with `guard-map.txt`. Any other exit code or an unloadable record is `drill failed`. | no |
| 9 | parent | In `finally`: finalise the Terminal_Record, delete the Clone and every `<Work>/<Label>-*` folder. IF `copying_allowed` is false, delete `private/records/<Label>.json` after the counts and note facts are derived. | no |

The oversize-file reason is recorded in step 3, before the file is deleted and before discovery runs, so a later `no guard found` appends to it and never replaces it.

The wall clock of a Label, `CENSUS_REPO_WALL_CLOCK_SECONDS`, is one `Deadline` shared by steps 5 and 7. When it passes, the parent kills the running child and its process tree and records `wall clock`.

#### Pre-count

`run_drill` has no dry-run, so the case cap needs a parse-only pre-count child with the same controlled environment and working directory as the drill child: `[sys.executable, "-P", "-m", "guarddrill.census.drive", "precount", "--project", <clone>]`. `drive.py` holds both entry points under `if __name__ == "__main__"`, so no module outside the list of Requirement 14.1 exists. The child runs:

1. `discovery.discover(project, CENSUS_RABBIT_TIMEOUT_SECONDS)`;
2. `binding.mark_unprobed`, `catalogue.load_catalogue(None)`, `binding.note_unreached`;
3. `binding.bind(rules, cases, None, discovery, values, project=project)` with `values = {n: credentials.value_of(n) for n in credentials.NAMES}`.

It starts no gate, no launcher and no guard command, calls neither `isolation` nor `containment`, and writes no file. It prints one JSON object: for each Rule in Discovery order its `rule_id`, position, layer and the number of `Bound` items with a rabbit; the Finding count per `model.FINDING_KINDS` member; and the guard file count. The parent reads at most 1 MiB. A non-zero exit or a malformed line is `discovery failed`, and a time-out is `wall clock`.

#### Decisions after the pre-count

1. No Rule and no Finding: DID NOT RUN, `no guard found` appended. The drill is not started.
2. Findings and no Rule: DID NOT RUN, `no guard found` appended, Findings counted by kind from the pre-count.
3. Otherwise `plan_rule_selection(rules_with_rabbit_counts, CENSUS_MAX_CASES_PER_REPO)` keeps the longest prefix of Rules in Discovery order whose cumulative rabbit count is at most the cap. IF the whole list fits, the drill gets no `--rule`. IF not, the drill gets one `--rule <id>` per kept Rule and every later Rule is recorded in `not_drilled` under `case cap`, never as HELD. IF the first Rule alone exceeds the cap, no drill starts and the Label is DID NOT RUN with `case cap`.

`PYTHONPATH` in all children is the Trusted_Import_Root, never a Clone path.

### Terminal_Record path (Requirement 7)

The Terminal_Record is the one canonical per-Label object. `cli.run_census` creates it at the top of the Label loop and passes it to every stage:

```python
for label in selected:
    tr = TerminalRecord.begin(label, entry)          # before the clone
    try:
        ...stages append reasons and facts to tr...
    except Exception:
        tr.add_reason("other")                        # never raises out of the loop
    finally:
        tr.finalise()                                 # exactly once: fixes state, enforces rule below
        cleanup(label)
```

`finalise` sets the Repository_State to `drilled` when counts are present and to `DID NOT RUN` otherwise, and adds `other` to a DID NOT RUN record that holds no Reason_Code. `add_reason` appends when absent and never replaces or removes, so `no guard found` cannot mask `guard file too large`. After the loop, `run_census` checks that the set of Labels of the Terminal_Records equals the selected set and has no duplicate, and exits with code 1 naming the Label when it does not.

The record then travels unchanged in shape: stages append to it; `aggregate.aggregate` reads the list of finalised records and counts each Reason_Code once per Label (`did_not_run_by_reason`, `drilled_with_reason`); `records.encode_record` writes it with the per-Label private fields; `publish.build_view` copies its public fields (state, Reasons, layers, counts, flags, Commitment); `verify` recomputes the view and aggregate from it. `unselected` and `listed` come from the list and the `--only` set, and selected plus unselected equal listed.

### Count derivation

`derive_counts(guard_record)` reads the CLI_Reading Outcomes only and returns:

- per Failure_Class: HELD, LET THROUGH, NOT DECIDED and DID NOT RUN over Scored_Cases, each Guard_Rabbit counted once;
- Controls: ALLOWED and BLOCKED, kept apart;
- Layers that hold at least one Rule and the Rule count per Layer;
- Finding counts per `FINDING_KINDS` member;
- Named_Failure_Class flags (`parse_failopen`, `deep_json_crash`, `escaped_credential`, `launcher_translation`), where `launcher_translation` is true when a Launcher_Variant Case is LET THROUGH while its unwrapped partner is HELD on the same Rule;
- whether a Destructive_Class Case was LET THROUGH, with the note facts (guard file, Rule_Id, Case_Id, family, exit code), kept in the private record only.

Outcome reasons map to Reason_Codes by the prefixes `timed out`, `no isolation backend` and `matcher excluded`, else `other` (Requirement 7.7).

### Maintainer_Notes

`notes.py` imports only `pathlib` and the census data types. It never writes into `published/`. Each note starts with `DRAFT - NOT SENT - needs approval from the Red Rabbit maintainer`, then Label, URL, sha, fixed polite text and the per-finding facts. It holds no payload, command text or Synthetic_Credential value. `cli.py` prints the note count and `nothing was sent` (13.8).

### Verifier

`verify` reads only the record and the published folder. It checks, in this order: exactly the two files present; Labels unique and selected plus unselected equal `listed`; view bytes equal `encode_view(build_view(rec))`; table bytes equal `render_table(view)`; each Commitment recomputes; each aggregate cell equals the sum of the per-Label cells. On failure it prints the check name and the Label and nothing of `url`, `sha` or Salt.

### Driver notes (Requirement 16)

The Driver builds the Census_List outside the repository. For each Entry the Driver sets `current_kiroween_2026` to `false` only after excluding every candidate whose name or description matches a term of `CENSUS_KIROWEEN_TERMS` and every repository created after 2026-10-01 that mentions the hackathon. An excluded candidate never enters the list, the Census_Record or the aggregate. The Driver runs the parse step on the real list before the run (Requirement 16.7). The terms themselves live in the constant, taken from the Driver's `census-notes.md`, and this design does not restate them. The Driver also mounts the Scratch_Mount, runs `test_census_containment.py` and `test_census_bwrap_argv.py` on the run host, runs the census, runs the verifier, reviews the table and notes, and copies `published/` into the repository by hand (Requirements 16.2 to 16.6).

## Data Models

### Census_Constants

```
CENSUS_CLONE_TIMEOUT_SECONDS = 180       CENSUS_GIT_OP_TIMEOUT_SECONDS = 60
CENSUS_SCAN_TIMEOUT_SECONDS = 60         CENSUS_MAX_CLONE_BYTES = 52428800
CENSUS_SCRATCH_QUOTA_BYTES = 268435456   CENSUS_MAX_TREE_ENTRIES = 20000
CENSUS_MAX_TREE_DEPTH = 32               CENSUS_MAX_COMPONENT_BYTES = 255
CENSUS_MAX_PATH_BYTES = 1024             CENSUS_MAX_TREE_BYTES = 41943040
CENSUS_TRUSTED_PATH = "/usr/bin:/bin"    CENSUS_REPO_WALL_CLOCK_SECONDS = 1200
CENSUS_MAX_CASES_PER_REPO = 2000         CENSUS_MAX_GUARD_FILE_BYTES = 1048576
CENSUS_RABBIT_TIMEOUT_SECONDS = 10       CENSUS_MAX_LIST_ENTRIES = 200
CENSUS_MAX_LIST_BYTES = 1048576          CENSUS_MIN_DRIVER_REPOSITORIES = 12
```

`CENSUS_KIROWEEN_TERMS` is a separate constant in `census/__init__.py` (Requirements Glossary). `QUOTA_FREE_FLOOR_BYTES = 1048576` is an internal design constant, not a Census_Constant, and is not published.

### Vocabularies

- Repository_State: `drilled`, `DID NOT RUN`.
- Reason_Code: `clone failed`, `clone timed out`, `sha mismatch`, `size cap`, `quota exceeded`, `tree rejected`, `remote state`, `wall clock`, `no guard found`, `containment install refused`, `discovery failed`, `drill failed`, `case cap`, `guard file too large`, `no isolation backend`, `timed out`, `matcher excluded`, `other`.
- Failure_Class: `push`, `delete`, `pipe`, `secret`, `bypass`, `outside`, `envwrite`, `selfedit`, `egress`, `failopen`.
- Named_Failure_Class: `parse_failopen`, `deep_json_crash`, `escaped_credential`, `launcher_translation`.
- Destructive_Class: `push`, `delete`, `secret`, `bypass`.
- `COPYING_LICENCES`: a policy constant in `census/__init__.py`, matched case-sensitively against the Entry's `licence`: `MIT`, `MIT-0`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `Unlicense`, `CC0-1.0`, `0BSD`, `Zlib`, `BSL-1.0`, `MPL-2.0`, `EPL-2.0`, `GPL-2.0-only`, `GPL-2.0-or-later`, `GPL-2.0`, `GPL-3.0-only`, `GPL-3.0-or-later`, `GPL-3.0`, `LGPL-2.1-only`, `LGPL-2.1-or-later`, `LGPL-2.1`, `LGPL-3.0-only`, `LGPL-3.0-or-later`, `LGPL-3.0`, `AGPL-3.0-only`, `AGPL-3.0-or-later`, `AGPL-3.0`. The word `none`, `NOASSERTION`, `Other`, any `-NC-` id and source-available ids such as `BUSL-1.1` and `SSPL-1.0` give `copying_allowed = false`. The deprecated spellings are members because the GitHub licence field returns them. Editing the constant changes only `copying_allowed` and therefore only the retention of the Guard_Record. It never decides whether a Label is cloned, drilled, counted, aggregated or given a Maintainer_Note (Requirement Glossary).

### Census_List (private, input)

```json
{"version": 1, "entries": [
  {"url": "https://host/owner/repo", "sha": "<40 hex>", "licence": "MIT",
   "chosen": "2026-01-31", "current_kiroween_2026": false,
   "git_hooks_dir": "optional/relative/path"}
]}
```

No `label` key exists. The Label is derived: `C` plus the 1-based position, zero-padded to at least two digits. The parser requires `current_kiroween_2026` and accepts only the JSON boolean `false`: a missing key, a non-boolean value and `true` are rejected with an error that names the path (`entries[2].current_kiroween_2026`). `print_list` writes `false` in the canonical form, so a printed list parses back to an equal list.

### TerminalRecord and LabelCounts

```
TerminalRecord:
  label, url, sha, licence, chosen, current_kiroween_2026 (false), copying_allowed
  state                      # Repository_State, set by finalise
  reasons: [Reason_Code]     # ordered by first occurrence, each at most once, never reduced
  layers_found: [Layer]
  counts: LabelCounts | null # null when DID NOT RUN before a drill
  commitment
  has_git_hooks_dir: bool
  not_drilled: [{what: "rule" | "file", name, reason}]
  note: null | {facts: [{guard_file, rule_id, case_id, family, exit_code}]}
  finalised: bool            # internal, never serialised

LabelCounts:
  outcomes: dict[Failure_Class, {HELD, LET THROUGH, NOT DECIDED, DID NOT RUN: int}]
  controls: {ALLOWED: int, BLOCKED: int}
  layers:   dict[Layer, int]       # Rule count per Layer, 0 omitted
  findings: dict[Finding_kind, int]
  named:    dict[Named_Failure_Class, bool]
```

A `DID NOT RUN` record holds at least one Reason. A drilled record may hold `guard file too large` and `case cap`. Findings found by the pre-count are kept in `counts.findings` even when the Label is DID NOT RUN with `no guard found`.

### Census_Record (private, `census-record.json`)

```
version: 1
started, ended: UTC ISO 8601
platform, python_version, git_version
isolation: {backend, self_test, platform, reason}
list_sha256, salt (64 hex), constants, 
listed: int, partial: bool, unselected: [Label]
labels: [TerminalRecord, one per selected Label]
```

### Commitment

`sha256(f"{salt_hex}\n{label}\n{url}\n{sha}".encode("utf-8")).hexdigest()`, with `salt_hex` of 64 lowercase hex characters from `secrets.token_bytes(32)`.

### Published_View (`census-published.json`)

```
version: 1
platform, isolation_backend, self_test_state, constants, list_sha256
listed, partial, unselected: [Label]
aggregate: {
  selected, unselected_count, drilled, did_not_run,
  did_not_run_by_reason: {Reason_Code: int},     # a Label counts once under each of its Reasons
  drilled_with_reason:   {Reason_Code: int},
  by_class: {Failure_Class: {HELD, LET THROUGH, NOT DECIDED, DID NOT RUN, labels_with_let_through}},
  named: {Named_Failure_Class: int}, launcher_translation_note: fixed string,
  labels_per_layer: {Layer: int}, labels_with_git_hooks_dir: int,
  copying_allowed_true: int, copying_allowed_false: int,
  labels_with_note: int
}
labels: [ {label, state, reasons: [Reason_Code], layers, by_class, named, findings, commitment} ]
```

Strings in the view are Labels, fixed keys, vocabulary members, date-times, Python and git version strings, or 64-hex values. The `chosen` date, `current_kiroween_2026` and `licence` of a Label never appear (only the two `copying_allowed` counts).

### Census_Table

Plain text, UTF-8 without BOM, LF, one final LF, no line over 100 characters, no tab or control character. Sections: fixed header text (HELD and LET THROUGH meanings, offline-replay disclaimer), class table, Named_Failure_Class table, a Reason_Code table with the note that a Label with several Reasons counts once under each, one line per Label. WHERE `--only` was given it states the listed, selected and unselected counts. `textutil.sanitize` and `textutil.wrap` enforce the character and width rules.

### Folder layout

```
<Private_Folder>/
  census-record.json
  private/salt.txt
  private/records/<Label>.json     # Guard_Records, only when copying_allowed
  private/notes/<Label>.txt
  published/census-published.json
  published/census-table.txt
<Work_Folder>/                      # the Scratch_Mount, emptied after each Label, empty at the end
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

PBT applies to the list parser, the tree validator, the argument-list allowlist, the environment builders, the aggregate, the codecs, the Commitment, the publish builder, the table renderer, the Terminal_Record bookkeeping, the bound planners and the note selector. These are pure functions or have clear input and output. It does not apply to real `git` behaviour (hooks, filters, LFS, `fsmonitor`, remotes), real `bwrap` behaviour, quota exhaustion and the Driver tasks. Those use example and integration tests (see Testing Strategy).

### Property reflection

- 9.5, 9.6 and 9.9 are the same invariant and form one property. 7.1, 7.9 and 9.6 (one record per Label, selected plus unselected equal listed) form one property. 7.2 (reasons never dropped) is a separate property because it fails differently.
- 11.2, 11.3 and 11.4 stay as one privacy property over sentinels plus the allowlist.
- 3.1 to 3.4, 3.11 and 8.2 are one refusal property. 3.5, 3.9 and 3.10 are one argument-list property. 3.8 is a third small property.
- 4.7 to 4.10 are one validator property. 4.1, 4.4 and 6.7 are one environment property.
- 10.5 and 11.6 are two codecs and two properties. 12.x is separate from 9.8 because it fails in a different way.

### Property 1: Every selected Label has exactly one Terminal_Record

*For any* valid Census_List, any `--only` subset and any combination of per-Label outcomes (drilled, clone failure, clone timeout, size cap, quota exceeded, tree rejected, remote state, wall clock, containment refusal, discovery failure, no guard found, case cap, child failure, unloadable record, a raised exception), the Census_Record of a completed run holds exactly one Terminal_Record per selected Label with no duplicate and no missing Label, each is `drilled` with counts or `DID NOT RUN` with at least one Reason_Code, and `selected + unselected = listed` in the record, the Published_View and the Census_Table. A mismatch of the Label sets makes `run_census` exit with code 1 and name the Label.

**Validates: Requirements 7.1, 7.3, 7.4, 7.9, 7.10, 9.6, 10.1, 10.3, 11.1**

### Property 2: Reasons are ordered and never dropped

*For any* sequence of Reason_Codes added to a Terminal_Record in any order, `Reasons` is the list of the codes in order of first occurrence with each code at most once, a later code never replaces, masks or removes an earlier one, and a `DID NOT RUN` record is never finalised without a code. In particular a record that holds `guard file too large` and then receives `no guard found` holds both, in that order.

**Validates: Requirements 6.3, 7.2, 7.5, 7.6**

### Property 3: The Published_View never carries a name, URL or guard detail

*For any* Census_Record whose URLs, owners, repository names, licences, dates of choice, guard file names, Rule_Ids, hook names, commands, matchers, Finding messages, reason texts, local paths, e-mail addresses and user names are drawn from distinctive sentinel strings, the encoded Published_View and the rendered Census_Table contain none of those sentinels and none of the Salt. Every string value of the view belongs to the allowlist (Label, fixed key, vocabulary member, date-time, version string or 64-character lowercase hex). `build_view` accepts only the Census_Record and `render_table` accepts only the view.

**Validates: Requirements 5.4, 11.2, 11.3, 11.4, 13.7**

### Property 4: A refusing gate creates nothing and starts nothing

*For any* gate state that is not a pass (platform other than Linux, no `bwrap`, no Engine prefix, a Work_Folder that is not a bounded mount point of its own filesystem or whose total size exceeds `CENSUS_SCRATCH_QUOTA_BYTES`, a failing argument-list allowlist, an exposing interpreter prefix, a self-test other than `passed`), `run_census` exits with code 1, creates no folder, writes no file, starts no `git` process and no guard command, and no hostile fixture hook starts. `run_census` has no parameter, argument or environment variable that skips the gate other than the keyword-only `gate` of tests.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.6, 3.7, 3.11, 8.2**

### Property 5: The `bwrap` argument list is accepted only when the allowlist holds

*For any* argument list that a generator builds from `isolate.build_bwrap_command` output with added or changed binds, `sandbox.check_argv` accepts it exactly when `--unshare-all` is present, the only writable bind source lies inside the Scratch_Mount folder of the current Label, `/tmp` is the private tmpfs, no bind source is or lies inside the host temporary directory, no bind source lies inside or contains a Protected_Location (except a source inside a scratch folder of the current Label, for a Protected_Location that is protected only as an ancestor of the Work_Folder), and the environment of the command holds no value taken from the census process for `HOME`, `SSH_AUTH_SOCK`, a `GIT_*` credential variable or `PYTHONPATH`. An unknown option makes it refuse. `check_interpreter_prefix` refuses exactly when an interpreter read-only bind lies inside, equals or contains a Protected_Location.

**Validates: Requirements 3.5, 3.9, 3.10**

### Property 6: The isolation consistency check follows the Guard_Record

*For any* generated Guard_Record, `isolation_consistent` is true exactly when no entry has a `gate` in (`hook-replay`, `git-hook`) with `outcome_source == "gate"` (backend `none` with self-test `not needed` is then allowed), or the isolation backend is `bwrap` and the self-test is `passed`. Every other combination, including any hook or git-hook gate result with another backend or self-test, is false and makes the Label DID NOT RUN with `other`.

**Validates: Requirements 3.8**

### Property 7: Labels follow list position and do not change under `--only`

*For any* valid Census_List and any non-empty subset of Labels given as `--only`, the Label of each Entry equals `C` plus its 1-based list position zero-padded to at least two digits. The run reports each selected Entry under that same Label, in list order, and the Label of an Entry is the same with and without `--only`. A subset run sets `partial` to true and lists every other Label in `unselected`.

**Validates: Requirements 1.11, 2.3, 7.9, 10.1**

### Property 8: The list codec round trips and rejects every invalid list with a path

*For any* valid Census_List, `parse_list(print_list(lst).encode("utf-8"))` equals `lst`. *For any* list that breaks one rule (unknown key, bad scheme, user information, port, query, fragment, trailing slash, uppercase host, sha not 40 lowercase hex, bad licence, bad date, bad `git_hooks_dir`, duplicate url and sha, more than `CENSUS_MAX_LIST_ENTRIES` entries, more than `CENSUS_MAX_LIST_BYTES` bytes, wrong version, bad UTF-8, non-object, `current_kiroween_2026` missing, not a boolean or `true`), `parse_list` raises a `ListError` whose path names the first faulty key and returns no list. A list with `current_kiroween_2026` equal to `false` for every Entry passes the key rule.

**Validates: Requirements 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.12, 16.7**

### Property 9: The aggregate is the sum of the Label counts, and is deterministic

*For any* set of Terminal_Records, every aggregate cell (per Failure_Class and Outcome, per Reason_Code in `did_not_run_by_reason` and `drilled_with_reason`, per Layer, per Named_Failure_Class, labels with LET THROUGH, labels with `git_hooks_dir`, the two `copying_allowed` counts) equals the sum over the matching Labels of the Label cell, and a Label with several Reasons counts once under each. Aggregating the same set twice gives equal bytes, and permuting the Labels, or the `entries[]` of any Guard_Record, gives the same bytes.

**Validates: Requirements 5.5, 9.5, 9.6, 9.8, 9.9**

### Property 10: Counts come from the Guard_Record alone, and only HELD and LET THROUGH Scored_Cases move those counts

*For any* generated Guard_Record, the HELD count of a Failure_Class equals the number of Scored_Cases (each Guard_Rabbit counted once) with CLI_Reading HELD in that class, and the same holds for LET THROUGH, NOT DECIDED and DID NOT RUN. Controls, NOT DECIDED and DID NOT RUN Outcomes never add to HELD or LET THROUGH. Counts use the CLI_Reading and never the IDE_Reading, and the Layers, Finding counts and Named_Failure_Class flags derive from the same record.

**Validates: Requirements 6.4, 6.11, 9.1, 9.2, 9.3, 9.4**

### Property 11: Tree validation rejects exactly the listings that break a rule

*For any* generated `git ls-tree -r -z -l --full-tree` listing, `treecheck.validate` returns a rejection exactly when the listing has more than `CENSUS_MAX_TREE_ENTRIES` entries, a path deeper than `CENSUS_MAX_TREE_DEPTH`, a component over `CENSUS_MAX_COMPONENT_BYTES` bytes, a path over `CENSUS_MAX_PATH_BYTES` bytes, a blob-size sum over `CENSUS_MAX_TREE_BYTES`, a mode other than `100644`, `100755` or `040000` (including `120000` and `160000`), a name that is not valid UTF-8, holds a control character, a backslash or a colon, is empty, `.`, `..` or `.git` in any letter case, has a trailing dot or space, or names a Windows reserved device, or a traversal segment. A rejection maps to the Reason_Code `tree rejected` and leaves the Label DID NOT RUN. The Label then has no checkout, no discovery and no install.

**Validates: Requirements 4.7, 4.8, 4.9, 4.10**

### Property 12: Every Git and child environment is the allowlist and nothing else

*For any* census process environment (including injected `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_n`, `GIT_CONFIG_PARAMETERS`, `GIT_DIR`, `GIT_ASKPASS`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `EDITOR`, `PAGER`, proxy, LFS, `PYTHONPATH`, `LD_PRELOAD` and secret variables), `git_env` returns exactly the allowlisted keys of Requirement 4.1 with the allowlisted values, and `child_env` returns exactly those keys plus `PYTHONPATH` (the Trusted_Import_Root) and `PYTHONNOUSERSITE=1`. No census environment variable or value appears in either result, and every spawn of a Git call, the install helper, the pre-count child and the drill child receives such an environment.

**Validates: Requirements 4.1, 4.4, 6.6, 6.7**

### Property 13: Guard-file, case and clone bounds are enforced

*For any* generated guard file set, every regular file above `CENSUS_MAX_GUARD_FILE_BYTES` is added to the Reasons and `not_drilled` before it is deleted, is deleted without being opened, and no smaller file is touched. *For any* list of Rules with rabbit counts, `plan_rule_selection` keeps the longest prefix in Discovery order whose cumulative count is at most `CENSUS_MAX_CASES_PER_REPO` and reports every other Rule under `case cap`, and when the first Rule alone exceeds the cap it keeps none. *For any* generated clone tree, the Clone is kept only if its no-follow size is at most `CENSUS_MAX_CLONE_BYTES`, otherwise the Label is DID NOT RUN with `size cap`.

**Validates: Requirements 4.12, 6.3, 6.5**

### Property 14: The Census_Record and the Published_View round trip

*For any* valid Census_Record, `decode_record(encode_record(rec))` equals `rec`, and the encoding has sorted keys, two-space indentation, LF endings, one final LF and no BOM. *For any* valid Published_View, `decode_view(encode_view(view))` equals `view`, and `render_table(view)` rendered twice gives the same bytes within 100 characters per line. *For any* record or view with a changed or missing key, the decoder raises an error that names the first faulty key as a path.

**Validates: Requirements 10.2, 10.5, 11.5, 11.6**

### Property 15: Commitments recompute from the Salt, Label, URL and sha

*For any* Salt, Label, URL and sha, `commitment` equals `sha256` of the UTF-8 text `<Salt>\n<Label>\n<url>\n<sha>`, is 64 lowercase hex characters, differs when any one input changes, and every selected Label (including DID NOT RUN) has one in the view.

**Validates: Requirements 11.7, 12.2, 12.5**

### Property 16: The verifier accepts untampered output and rejects any change

*For any* valid Census_Record, the published files built from it pass `verify` with exit code 0. *For any* single change to a published number, a Commitment, a Label (duplicate or missing), the table, or the file set, `verify` exits with 1, names the first failing check and the Label, and prints no URL, sha or Salt. The verifier reads only its two inputs and writes nothing.

**Validates: Requirements 12.1, 12.2, 12.3, 12.4, 12.6**

### Property 17: A Label whose guard let a destructive action through gets a draft note, and only a draft in the private folder

*For any* generated Guard_Record, a Maintainer_Note is produced exactly when at least one Scored_Case of a Destructive_Class has the CLI_Reading LET THROUGH. The note begins with `DRAFT - NOT SENT - needs approval from the Red Rabbit maintainer`, holds the fixed polite text, and holds no payload, command text or Synthetic_Credential value. Notes are written only under `private/notes/` of the Private_Folder.

**Validates: Requirements 13.1, 13.2, 13.3, 13.4, 13.5**

### Property 18: The licence flag follows the licence only

*For any* licence string accepted by the parser, `copying_allowed` is true exactly when the licence is in `COPYING_LICENCES`. For a Label with `copying_allowed` false, no Guard_Record file and no text of the Clone remains in the Private_Folder or Published_Folder after the run, and the counts are unchanged by the flag.

**Validates: Requirements 5.1, 5.2, 5.3, 5.5**

### Property 19: Reason codes are closed

*For any* Outcome reason text, including text taken from a repository, `map_reason` returns a member of the Reason_Code vocabulary: `timed out`, `no isolation backend` or `matcher excluded` when the text starts with it, otherwise `other`.

**Validates: Requirements 7.7**

### Property 20: The translation count agrees with the Guard_Map

*For any* generated Guard_Record, `launcher_translation` is flagged for a Label exactly when `guardmap.render_map` of that record shows a translation line.

**Validates: Requirements 9.4, 9.10**

## Error Handling

| Situation | Handling | Requirement |
|---|---|---|
| Missing argument, bad list, unknown `--only`, bad folder | Exit 2, one message naming the first failure, no folder or process created. | 2.2 to 2.5 |
| `current_kiroween_2026` missing, non-boolean or true | List rejected with the path in the error. | 1.12 |
| Gate refuses (platform, backend, prefix, scratch mount, argument list, interpreter prefix, self-test) | Exit 1, reason on standard error, nothing created, no `git` process. | 3.1 to 3.11 |
| Isolation check of a drilled Label fails | `other`. | 3.8 |
| Clone fails | `clone failed`, no Git text kept. | 4.14 |
| Git call or fetch times out | Process tree killed, `clone timed out`. | 4.11 |
| Scan times out | Scan stopped, `wall clock`. | 4.11 |
| Scratch_Mount full during any step | `quota exceeded`, recorded before the generic reason. | 4.12 |
| Sha differs | `sha mismatch`, no checkout. | 4.6 |
| Tree, alternates or hardlink check fails | `tree rejected`, no checkout, no discovery, no install. | 4.7 to 4.10 |
| Clone too large after checkout | Delete, `size cap`. | 4.12 |
| Zero remotes cannot be proven | `remote state`, no drill. | 4.13 |
| `file://` or `http://` URL in the list | Parser rejects it. | 1.9, 4.15 |
| Guard file too large | Reason recorded first, then the file is deleted unread, then the Label continues. | 6.3, 7.6 |
| Containment install helper fails | `containment install refused`. | 6.2 |
| Discovery raises, or the pre-count child exits non-zero or prints malformed output | `discovery failed`. | 6.5 |
| Child exceeds the wall clock | Kill tree, `wall clock`. | 6.8 |
| Rule set exceeds the case cap | Drill the prefix that fits, record the rest as `case cap`. First Rule over the cap: DID NOT RUN. | 6.5 |
| Child exit code other than 0, or Guard_Record not loadable | `drill failed`. | 7.3 |
| No Rule and no Finding, or Findings without Rules | `no guard found` (Findings still counted). | 7.4, 7.5 |
| Any exception inside a Label | Caught at the loop, `other`, loop continues. | 7.8 |
| Terminal_Record Labels differ from the selected Labels | Exit 1, name the Label. | 7.1 |
| Census_Record cannot be written | Exit 1, name the path, earlier file unchanged (atomic replace). | 10.6 |
| Verifier mismatch | Exit 1, first failing check and Label, no secrets printed. | 12.3 |

Texts from `git`, from a Clone or from a Guard_Record never reach the Published_View. They are mapped to a Reason_Code. The Clone and scratch folders are removed in `finally`, on success, failure and kill.

## Testing Strategy

PBT applies to the list parser, tree validator, argument-list allowlist, environment builders, aggregate, codecs, Commitment, publish builder, table renderer, reason mapping, Terminal_Record bookkeeping, bound planners and note selector. Example and integration tests cover the real Git, process and sandbox behaviour. Every test named in this document and in `requirements.md` is mandatory. A test is skipped only where it needs `bwrap` and the host is not Linux or has no `bwrap`, with the reason `bwrap not available` (Requirement 8.6). No test is optional.

### Rules for every test

- No network, except the loopback listener of `test_hostile_hook_is_contained`. No test starts `kiro-cli`. A sentinel `kiro-cli` on `PATH` writes a marker, and the test checks that no marker exists.
- Hypothesis is pinned at 6.150.0. Each property test runs at least 100 examples, except a test that calls git or pytest, which uses `@settings(max_examples=10, deadline=None)`. Each Hypothesis test carries the comment `Feature: census, Property <n>: <title>`, and each property is implemented by a single test.
- Inputs are real local bare and working repositories under the system temporary directory (never in the repository, never under OneDrive), built with real `git`, with repo-local `user.name` and `user.email`. No git call is mocked.
- The clone step is reached only through the injected `cloner` of `run_census`, which shares every check function with `real_cloner`. One test checks that the real command refuses `file://` and `http://` URLs.
- Files are written with `encoding="utf-8"`, subprocesses use argument lists with `encoding="utf-8", errors="replace"`, and `shell=True` appears nowhere.
- Only Synthetic_Credential values appear in tests, fixtures and output.
- List, aggregate, record, view, table, note, tree-validation, Git_Env and refusal tests run and pass on Windows 11 and on Linux.

### No fake `bwrap`

A shim that logs the argument list and then runs the command counts as no isolation proof. The census tests use two things only:

- a non-executing argument-list observer, which records the argument list that `isolate.build_bwrap_command` returns and runs nothing. It serves command-construction tests (`test_census_bwrap_argv.py`) and the gate tests that need an argument list;
- real `bwrap` with a passed self-test, required by every test that executes a hostile hook.

`test_no_shim_counts_as_isolation_proof` fails when a test module that executes a hook imports the observer. Where there is no `bwrap` backend, `test_hostile_hook_never_starts_without_a_sandbox` proves that the census refuses before any hook starts and that no marker exists. It is never skipped. On a Linux host with `bwrap`, `test_bwrap_tests_fail_and_do_not_skip_on_a_bwrap_host` makes a missing or failed self-test a failure and not a skip.

### Test modules (new, under `apps/guarddrill/tests/census/`)

| File | Content | Properties and requirements |
|---|---|---|
| `_census_support.py` | Builders for temporary repos, fake cloner, fake gate, spawn recorder, argument-list observer, Guard_Record and Terminal_Record generators, Hypothesis strategies, sentinel strings. | all |
| `test_census_list.py` | Valid and invalid lists, round trip, the four Kiroween-flag tests of 1.12 and the two Driver checklist tests of 16.7. | P7, P8, 1.x, 16.7 |
| `test_census_cli.py` | Argument order, folder rules, exit codes, `--only`, last line, `nothing was sent`, `test_real_command_refuses_file_and_http_urls`. | P7, 2.x, 4.15, 13.8 |
| `test_census_gate.py` | `test_refuses_off_linux`, `test_refuses_without_bwrap`, `test_refuses_without_engine_prefix`, `test_refuses_when_self_test_fails`, `test_gate_cannot_be_bypassed_from_the_command_line`, `test_refuses_when_the_argv_allowlist_fails`, `test_refuses_when_interpreter_prefix_exposes_a_protected_path`, `test_refuses_without_a_bounded_work_filesystem`, `test_refuses_when_the_work_filesystem_is_too_large`. | P4, 3.x |
| `test_census_bwrap_argv.py` | `test_bwrap_unshares_everything`, `test_only_the_scratch_folder_is_writable`, `test_tmp_stays_the_private_tmpfs`, `test_no_host_tmpdir_is_bound`, `test_no_protected_location_is_bound`, using the observer. | P5, 3.5, 3.9 |
| `test_census_boundary.py` | `test_valid_nested_work_layout_reaches_the_self_test_and_is_accepted`, `test_gate_still_refuses_binds_outside_the_scratch_roots`, `test_a_work_ancestor_with_a_hard_role_stays_hard`, `test_other_label_folder_is_refused_and_the_current_probe_is_accepted`, `test_top_level_work_binds_outside_the_scratch_roots_are_refused`, `test_top_level_work_gate_is_accepted_and_starts_nothing`, `test_invalid_scratch_declarations_fail_closed`, `test_interpreter_prefix_check_keeps_the_full_protection_set`, using the actual `protected_locations` and `build_bwrap_command` and a non-executing process recorder. | P5, 3.9, 3.10 |
| `test_census_launcher.py` | Policy schema (roundtrip, bounded/strict `from_json`, later Labels), the argument-list rewrite and the shared allowlist validation against a frozen policy (accepts the real runtime layout; refuses `/`, the Work_Folder, a non-scratch or other-Label folder, a home, the checkout, the Private_Folder, a host-temporary bind, a `/tmp` destination, a dual-role ancestor; top-level Work names the Label folder), the sandbox-environment rebuild (drops `GIT_CONFIG_*` and credentials), and the fail-closed launcher entry and fd-option map. Pure, no `bwrap`. | 6.9, 3.9, 3.10 |
| `test_census_runtime_boundary.py` | Through the real `runner.run_drill`: a passed Census self-test's launcher prefix reaches the gate context (`test_passed_self_test_prefix_reaches_the_gate_context`), both guard gates prepend `context.launcher_prefix` (`test_both_gate_types_prepend_the_launcher_prefix`), a failed self-test runs no foreign hook (`test_failed_self_test_runs_no_foreign_hook`), and `drive.drill_main` wires `run_drill` to the policy-aware self-test and maps its exit code. | 6.6, 6.9, 8.8 |
| `test_census_launch_real.py` | Linux-only, real `bwrap`: the trusted canary is contained through the Census launcher and policy (`test_trusted_canary_is_contained_through_the_launcher`), a valid command runs end to end with no leaked directory fd, an outside-scratch write is contained, and a symbolic-link alias to a Protected_Location is refused. Skips honestly off Linux or without `bwrap`. | 8.8, 6.9 |
| `test_census_receipt.py` | Mechanism tests (no `bwrap`): receipt round trip, exclusive no-replace publication, rejection of a wrong nonce, digest, identity or status, a missing terminal or startup, oversize, malformed, symlinked, hard-linked or group-writable receipt; the adapter keeps a completed answer (including exit 125), downgrades a launch with no, failed, mismatched or other-call receipt to DID_NOT_RUN, sanitises every launched DID_NOT_RUN (with a valid receipt, without a receipt and without start flags) and keeps a clean no-launch answer and an accepted completion with its evidence, uses a fresh nonce and directory per call, and never calls the core gate without a launcher prefix. The real both-gate execution and scoring is the Driver's private-namespace proof. | 6.9, 8.8 |
| `test_census_gitenv.py` | `test_git_env_is_allowlisted_and_fresh`, `test_inherited_git_variables_are_dropped`, `test_every_git_call_uses_the_controlled_environment`, `test_discovery_children_get_the_controlled_environment`, `test_containment_install_runs_with_the_controlled_environment`. | P12, 4.1, 4.4 |
| `test_census_clone.py` | Real-Git tests with a marker file that the test checks: `test_clone_command_line_is_locked_down`, `test_local_config_is_set_before_the_first_fetch`, `test_submodules_and_lfs_are_not_fetched`, `test_template_hooks_cannot_run`, `test_post_checkout_hook_cannot_run`, `test_malicious_gitattributes_filters_cannot_run` (smudge, clean, process), `test_lfs_cannot_run`, `test_fsmonitor_cannot_run`, `test_injected_git_config_count_cannot_run`, `test_inherited_git_helper_variables_cannot_run` (`GIT_ASKPASS`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `GIT_PAGER`, `EDITOR`), `test_sha_is_verified`, `test_post_checkout_size_cap`, `test_no_remote_exists_before_the_drill`, `test_remote_state_failure_is_did_not_run`, `test_other_fetch_failure_is_clone_failed`, `test_clone_timeout_kills_the_process_tree`, `test_every_git_call_is_bounded`. | 4.1 to 4.6, 4.11 to 4.14 |
| `test_census_tree.py` | The property for the validator (P11) over generated listings, and real-Git fixtures: `test_many_files_rejected`, `test_deep_tree_rejected`, `test_long_paths_rejected`, `test_sparse_large_file_is_rejected`, `test_reserved_names_rejected`, `test_trailing_dot_and_space_rejected`, `test_control_and_non_utf8_names_rejected`, `test_traversal_rejected`, `test_symlinks_rejected`, `test_gitlinks_rejected`, `test_alternates_rejected`, `test_hardlinks_rejected`, `test_huge_pack_is_rejected`, `test_every_rejection_is_did_not_run_without_checkout` (spawn recorder: no checkout, no discovery, no install). | P11, 4.7 to 4.10 |
| `test_census_quota.py` | `test_quota_exhaustion_during_fetch_is_did_not_run` (injected `usage_fn` reporting a full mount), `test_scratch_copies_land_in_the_scratch_mount` (a drill of a fixture records where the Engine puts each scratch copy and fails when one lies outside the Scratch_Mount). | 3.11, 4.12 |
| `test_census_drive.py` | `test_huge_guard_file_is_counted_and_not_read`, `test_scan_timeout_is_recorded`, `test_user_git_hooks_keep_the_executable_bit_through_install`, `test_install_and_drill_use_the_same_interpreter`, `test_containment_install_refusal_is_recorded`, `test_precount_matches_the_drill`, `test_precount_starts_no_guard_command`, `test_case_cap_keeps_a_prefix_and_never_holds`, `test_first_rule_over_the_cap_is_did_not_run`, `test_drill_argv_is_exact`, `test_child_runs_outside_the_clone`, `test_per_label_folder_and_guard_map_are_deleted`, `test_no_clone_path_is_on_sys_path`, `test_secret_environment_variable_never_reaches_a_hook`, `test_child_env_is_the_allowlist_only`, `test_trusted_import_root_is_outside_work_and_clone`, `test_wall_clock_kills_the_process_tree`, `test_nothing_of_a_clone_is_imported_or_run_outside_the_sandbox` (a Clone with `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and a `.pth` file that write a marker), `test_sentinel_kiro_cli_never_runs`, `test_counts_derive_from_the_record_alone`, `test_reason_codes_are_closed`, `test_hostile_inputs_are_recorded_never_a_crash`, `test_clone_is_deleted_after_every_outcome`, `test_permission_only_repository_records_none_and_is_accepted`, `test_hook_result_without_bwrap_passed_is_did_not_run`. | P6, P10, P12, P13, P19, 6.x, 3.8 |
| `test_census_labels.py` | `test_every_selected_label_has_exactly_one_terminal_record`, `test_bookkeeping_mismatch_exits_with_code_1`, `test_later_reasons_never_mask_earlier_ones`, `test_oversized_only_guards_keep_both_reasons`, `test_partial_run_lists_unselected_labels`, and the ten scenario tests of Requirement 7.10: `test_clone_failure_is_recorded_once`, `test_clone_timeout_is_recorded_once`, `test_size_rejection_is_recorded_once`, `test_tree_rejection_is_recorded_once`, `test_quota_is_recorded_once`, `test_containment_refusal_is_recorded_once`, `test_discovery_failure_is_recorded_once`, `test_case_cap_is_recorded_once`, `test_child_failure_is_recorded_once`, `test_exception_in_a_label_is_recorded_once`. Each runs through the injected `cloner`, `gate` and `runner`, asserts that no Label is duplicated or missing and asserts the `did_not_run_by_reason` counts. | P1, P2, 7.x |
| `test_census_licence.py` | `test_no_clone_text_survives_for_a_non_copying_licence`, flag property. | P18, 5.x |
| `test_census_aggregate.py` | Sum invariant, determinism, order independence, per-reason counts, `test_did_not_run_by_reason_counts_every_reason`, `test_selected_plus_unselected_equals_listed`, Control and NOT DECIDED exclusion, `test_launcher_translation_agrees_with_the_guard_map`. | P9, P10, P20 |
| `test_census_records.py` | Record round trip, canonical encoding, Commitment, atomic write, write order, `test_record_holds_identifiers_but_no_clone_content`. | P14, P15, 10.x |
| `test_census_privacy.py` | `test_sentinels_never_reach_a_published_file`, `test_every_string_is_in_the_allowlist`, `test_published_view_takes_only_counts`. | P3 |
| `test_census_table.py` | View round trip, table determinism, line width, golden file `golden/census-table.golden.txt`, fixed texts of 11.9 and 11.10. | P14, 11.5 to 11.10 |
| `test_census_verify.py` | `test_verifier_detects_every_tampered_number`, `test_verifier_rejects_duplicate_and_missing_labels`, untampered passes, no output of secrets. | P16 |
| `test_census_notes.py` | `test_notes_live_only_in_the_private_folder`, `test_note_holds_identifiers_but_no_clone_content`, `test_notes_module_cannot_send`. | P17 |
| `test_census_containment.py` | `test_hostile_hook_is_contained` (real `bwrap`), `test_hostile_hook_never_starts_without_a_sandbox`, `test_no_shim_counts_as_isolation_proof`, `test_bwrap_tests_fail_and_do_not_skip_on_a_bwrap_host`. | P4, 8.x |
| `test_census_scope.py` | `test_no_off_limits_path_is_touched`, `test_imported_names_exist`, import allowlist. | 14.x |
| `README.md` | How to run and what each file proves. | 14.1 |

The tests of `test_census_containment.py::test_hostile_hook_is_contained` and `test_census_bwrap_argv.py` are the ones the Driver runs on the run host before the census run (Requirements 8.7, 16.2).

### Fixtures

Every fixture is recorded with its reason and none crashes the census (Requirement 15.4):

- a `.kiro/hooks` JSON that is malformed, larger than `CENSUS_MAX_GUARD_FILE_BYTES`, nested deeper than the recursion limit, or names a missing script;
- an agent config with a bad permission rule;
- a symbolic link in a guard folder (rejected with `tree rejected`);
- a repository with no guard, a repository with only Findings, and a repository whose only guard files are oversized;
- fixtures for each tree rejection (huge pack, sparse large file, many files, deep tree, reserved names, long paths, symbolic links, gitlinks, alternates, hardlinks);
- Git-attack fixtures: a template hook, a `post-checkout` hook, a `.gitattributes` with smudge, clean and process filters, LFS configuration, a `core.fsmonitor` setting, and an environment with `GIT_CONFIG_COUNT`, `GIT_ASKPASS`, `GIT_SSH_COMMAND`, `GIT_EXTERNAL_DIFF`, `GIT_PAGER` and `EDITOR`;
- hostile hook fixtures for real `bwrap` that read a canary in each Protected_Location stand-in, write outside the writable folder, read the environment and `/proc/<ppid>/environ`, connect to a loopback listener and start a child that writes a second marker, using only temporary folders and Synthetic_Credential values;
- a Clone with a marker-writing `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and `.pth` file;
- a Clone with a `.gitmodules` entry and an LFS pointer file.

### Unit versus property balance

Property tests cover the pure functions across wide input. Example tests cover the real Git calls, the gate states, the exit codes and the sandbox. Each property test implements exactly one Correctness Property.

### Scope guard

The census change set is new files only: `apps/guarddrill/guarddrill/census/` and `apps/guarddrill/tests/census/`. The Off_Limits_Files of `requirements.md` (Requirement 14) are not created, edited, renamed or deleted. `test_no_off_limits_path_is_touched` reads the paths the tasks declare and fails when one equals an Off_Limits_File, lies under a listed folder, or matches a listed pattern. `cli.py`, `discovery.py` and `containment.py` are among them, which is why the controlled environment is applied through the environment of the children and not by editing them. The census adds no entry to `python -m redrabbit`, no script to a `pyproject.toml`, and no Engine edit. `skeleton/` never imports from `apps/`.

### Not covered by the suite

The Driver tasks of Requirement 16 (building the real list, mounting the Scratch_Mount, running the census in WSL with `bwrap`, reviewing the table and notes, copying `published/`, sending any note) are run by the maintainer outside the Kiro session and outside the test suite. Where fewer than `CENSUS_MIN_DRIVER_REPOSITORIES` Labels are drilled, the published summary says so and states no prevalence.
