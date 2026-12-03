# Design Document

## Overview

The slice spec adds two subcommands to `python -m redrabbit`: `drill` runs every stored rabbit past the project's gates inside the existing containment and writes a drill record plus a promise map, and `render` re-renders both maps from a stored record. All gate machinery already exists in `skeleton/redrabbit/` (`run_all_gates`, `run_gate_with_baseline`, `ReviewerGate`, `agents.guarded_run`, `run_headcount`, `promisemap.gate_ratings`). The slice wires those pieces together and adds what is missing: input validation, the rabbit manifest, a user-supplied reviewer agent with a read-only check, a second reply form for the reviewer, an extended record, and two pure renderers.

### Design decisions

These decisions carry over from the requirements phase and are not reopened here.

- **One command, validate first.** Every input is checked before containment is verified, before the first worktree exists and before anything is written (Requirement 2). Input faults exit 2, containment and headcount faults exit 1, and a completed drill exits 3 if any clean gate baseline was red, otherwise 0 whatever the rabbit verdicts are. Codes 1 and 2 take precedence over 3 (Requirement 5).
- **Spec and agent config come from the base commit.** `requirements.md` and the User_Reviewer config are read with `git show <sha>:<path>`, never from the working tree. The config bytes are hashed, and the hash is checked again right before each agent launch.
- **The user's agent is never written.** The gate does not write a config for a User_Reviewer. The Read_Only_Check refuses an agent that could write.
- **One agent run per rabbit for a User_Reviewer.** The Verdict_Form carries no rabbit id, so one prompt covers one rabbit. The Built_In_Reviewer keeps one run per criterion.
- **A reply counts only with a well-formed verdict line.** Anything else is `DID_NOT_RUN`.
- **One computed view feeds both maps.** `Map_View` is built from a `DrillRecord` alone. The text and HTML renderers only format it.
- **The maps are rendered from the record read back from disk.** The drill and `render` therefore write the same bytes (Requirement 14.8).
- **The reviewer runs on Kiro's V3 engine.** Every reviewer launch passes `--v3` right after `chat`, because the V2 engine in kiro-cli 3.5 does not load project agents in headless mode; the drill record keeps `engine: v3` in the reviewer settings.
- **The acceptance run is the driver's job.** No test and no Kiro session starts `kiro-cli` (Requirements 15 and 16).
- **Credits are confirmed on the command line, as `plant` does.** `drill` refuses to start when a selected gate starts `kiro-cli` and `--confirm-credits` is missing: it prints the Credit_Plan and exits 2 after the input checks and before containment, so nothing is started and nothing is written (Requirement 17). One predicate, `inputs.gates_spend_credits`, decides which gate lists spend credits, and the MCP `drill` tool calls the same function. There is no prompt and no environment variable.

### Research summary

The design rests on the code in `skeleton/redrabbit/`, read for this document. The findings that shape it:

| Finding | Source | Consequence |
|---|---|---|
| `run_all_gates` records a planted rabbit only when a rabbit-scoped or pytest gate plants it. Promise-scoped gates use a clean worktree and plant nothing. | `drill.py` `_run_promise_gate`, `_run_rabbit_gate` | The User_Reviewer gate must be promise-scoped (`scope = "promise"`), which also gives the clean Base_Commit worktree of Requirement 7.7. A reviewer-only drill needs `skipped_rabbit_ids` to list every rabbit (Requirement 5.4). |
| `agents.guarded_run` always calls `write_config(worktree, spec)`, which would overwrite the user's tracked config in the worktree. | `agents.py` | `guarded_run` gains an optional `existing_config` argument that skips the write and checks the file hash right before launch. |
| `agents.launch_args` needs an `AgentSpec` for the name and the trust flags. | `agents.py` | A small `AgentSpec` is derived from the user config (`name`, `tools=("read",)`, `trusted=("read_file",)`, `write_root=None`). |
| `permissionrule.evaluate_rules` is pure and already maps `fs_write`, `str_replace`, `read_file` and `execute_pwsh` payloads to capabilities. | `permissionrule.py` | The Read_Only_Check reuses it. Its rule-shape validator `_validate_rules` is made public as `validate_rules`. |
| `ReviewerSettings` and `DrillRecord` are plain dataclasses with explicit codecs. New fields with defaults keep every existing test and old record loadable. | `records.py` | `criteria` and the Reviewer_Identity fields are added with defaults. |
| `replay.py` already owns `_git`, `_resolve_commit`, `_patch_id`, `_version`, `_git_version` and `_cleanup`. | `replay.py` | The new `drillcmd` module imports them. `replay.main` imports `drillcmd` inside the function, so there is no import cycle. |
| `parse_markers` only trusts the last full, case-sensitive marker line of a rabbit. | `reviewer.py` | The new reply parser builds on it and keeps its fail-closed behaviour. |
| `run_headcount` compares `planted_count` with the rabbit count minus `skipped_rabbit_ids`. | `headcount.py` | A patch that does not apply produces a count mismatch and exit 1 (Requirement 5.3). |
| `promise_map` and `gate_ratings` read only the verdict string and the gate in the key. | `promisemap.py` | `Map_View` reuses both. Rabbits with no answer are taken from `record.rabbits`, because `promise_map` has no row for them. |
| `plant` already refuses without `--confirm-credits`: `run_plant` calls `prepare`, and when `plan.confirm_credits` is false it prints `plan_text` and `CREDITS_LINE` and returns 2 before `pipeline.run`. | `planter/cli.py` | The drill takes the same shape: refuse after `prepare`, before `execute`. |
| The MCP `drill` tool decides "credit call" with its own `_drill_is_credit` (`"reviewer" in gates`, default gates when absent), and its child command `drill_argv` passes no confirm flag. | `mcpserver/linetools.py`, `childcmd.py` | The tool's check moves to the shared predicate, and `drill_argv` must pass `--confirm-credits` for a confirmed call, or the child would now refuse (Requirement 17.2). |
| The sample B reviewer (`rr-reviewer.json`) has `tools: ["read"]`, deny rules for `fs_write` on `**` and `shell` on `*`, a `model`, and ends its reply with `AGENT: rr-reviewer-v1` then a `VERDICT:` line. | `red-rabbit-sample-b/.kiro/agents/rr-reviewer.json` | It passes the Read_Only_Check, and `guarded_run` accepts its `AGENT:` line. |

## Architecture

```mermaid
flowchart TD
    CLI["replay.main<br/>drill / render subparsers"] --> DC[drillcmd.run_drill]
    CLI --> RC[rendercmd.run_render]

    subgraph Validate["Validation (no worktree, no write)"]
        DC --> IN[inputs: repo, spec, gates, seeds]
        IN --> MF[manifest: parse, build CodeRabbits]
        MF --> UR[userreviewer.load_user_reviewer]
        UR --> RO[readonly.check_read_only]
    end

    RO --> CT[containment.verify + snapshot_remotes]
    CT --> RUN[drill.run_all_gates]
    RUN --> ASM[drillcmd.assemble_record]
    ASM --> WR[outfiles: drill-record.json]
    WR --> HC[headcount.run_headcount on record read back]
    HC -->|HeadcountError| STOP[exit 1, no maps]
    HC -->|pass| MV[mapview.build_map_view]

    RC --> LD[rendercmd.load_record]
    LD --> MV
    MV --> TX[maptext.render_text]
    MV --> HT[maphtml.render_html]
    TX --> OUT[outfiles: promise-map.txt]
    HT --> OUT2[outfiles: promise-map.html]

    RUN -.-> G1[PytestArmGate examples / full]
    RUN -.-> G2[ReviewerGate built-in]
    RUN -.-> G3[UserReviewerGate]
    G3 --> AG[agents.guarded_run existing_config]
    G3 --> RP[replyparse.parse_reply]
```

The left half touches git read-only and the file system read-only. The first side effect is `containment.snapshot_remotes`, followed by worktrees through `run_all_gates`. The renderers sit on the right and never touch git, the file system or the clock.

### Sequence of one drill

```mermaid
sequenceDiagram
    participant U as User
    participant D as drillcmd
    participant G as git
    participant E as run_all_gates
    participant H as headcount
    U->>D: drill --repo --spec --rabbits --out
    D->>G: rev-parse HEAD, git show requirements.md
    D->>D: parse criteria, read manifest, build rabbits
    D->>G: git patch-id --stable per diff
    D->>G: git show agent config (if --reviewer-agent)
    D->>D: read-only check
    D->>G: containment.verify, snapshot_remotes
    D->>E: gates, rabbits, seeds, context
    E-->>D: GateRun, DrillLedger
    D->>D: remove leftover worktrees, assemble record
    D->>D: write drill-record.json
    D->>H: run_headcount(record read back)
    H-->>D: report or HeadcountError
    D->>D: render maps from the record read back, write both
    D-->>U: text map on stdout, exit 0 (green baselines) or 3 (any red baseline)
```

## Components and Interfaces

All new modules live in `skeleton/redrabbit/`. None imports from `apps/`.

### Changed modules

| Module | Change |
|---|---|
| `records.py` | `DrillRecord.criteria: list[Promise]` (default empty). `ReviewerSettings` gains `kind`, `config_path`, `config_sha256` (defaults `"built-in"`, `None`, `None`) and `engine` (default `"v3"`). The codec reads and writes them. `RABBIT_ID_RE` becomes a public alias of `_RABBIT_ID_RE`. |
| `agents.py` | New `ExistingConfig(relpath, sha256)` and `user_spec(name)`. `guarded_run(..., existing_config=None)` skips `write_config` when given and returns `DID_NOT_RUN` with both hashes when the file differs at launch. |
| `permissionrule.py` | `_validate_rules` is renamed `validate_rules`; the old name stays as an alias. |
| `inputs.py` | Gains `CREDIT_GATES = ("reviewer",)` and `gates_spend_credits(gate_names)` (Requirement 17.1). |
| `mcpserver/linetools.py`, `mcpserver/childcmd.py` | `_drill_is_credit` calls `inputs.gates_spend_credits`. `drill_argv` gains `confirm_credits: bool = False` and appends `--confirm-credits` when true, as `plant_argv` does (see `wiring`). |
| `replay.py` | `main` registers `drill` and `render` through `drillcmd.add_subparsers`, imported inside `main`. The `replay` command and `replay._cleanup` (which propagates `WorktreeRemoveError`) are unchanged; the drill uses its own capturing `drillcmd.cleanup_captured`. |

### New modules

#### `inputs.py`

```python
class InputError(ValueError): ...      # exit code 2, message already names the offender

@dataclass(frozen=True)
class SpecInfo:
    spec_rel: str                      # Repo-relative, "/" separators
    sha256: str                        # of the requirements.md bytes
    criteria: tuple[Promise, ...]      # parse_requirements order

def resolve_repo(repo: Path) -> tuple[Path, str]              # (repo, 40-char base commit)
def read_requirements(repo: Path, base_commit: str, spec: Path) -> SpecInfo
def check_gate_names(names: Sequence[str]) -> tuple[str, ...]
def check_seeds(seeds: Sequence[int]) -> tuple[int, ...]
CREDIT_GATES: tuple[str, ...] = ("reviewer",)
def gates_spend_credits(gate_names: Sequence[str]) -> bool    # pure: any(name in CREDIT_GATES)
```

`gates_spend_credits` is the Credit_Predicate (Requirement 17.1). It reads the names only, never an argument value, an environment variable or a file, and it makes no check of the names (`check_gate_names` does that). It lives in `inputs.py` because both `drillcmd` and `mcpserver/linetools.py` already import that module, so neither imports the other for it. It takes the effective list: a caller with no `--gates` or no `gates` argument passes `DEFAULT_GATES`. A scan test pins `CREDIT_GATES` to the gate set: every `GATE_NAMES` entry outside `CREDIT_GATES` is a key of `gate.PYTEST_GATES`, so a new gate that starts `kiro-cli` fails the test until someone decides.

`resolve_repo` runs `git rev-parse --show-toplevel` and `replay._resolve_commit(repo, "HEAD")`. `read_requirements` resolves a relative `--spec` against the Repo, rejects a path whose real path leaves the Repo, runs `git show <sha>:<spec_rel>/requirements.md` as bytes, decodes UTF-8, calls `parser.parse_requirements`, and rejects no criteria or a repeated id. The message for a missing section includes the parser warnings.

#### `manifest.py`

```python
@dataclass(frozen=True)
class ManifestEntry:
    diff: str
    criterion: str
    description: str

def parse_manifest(text: str, diff_names: Collection[str],
                   criterion_ids: Sequence[str]) -> tuple[ManifestEntry, ...]   # pure
def load_rabbits(folder: Path, repo: Path, criteria: Sequence[Promise]
                 ) -> list[tuple[CodeRabbit, str]]
```

`parse_manifest` is pure. It takes the manifest text, the names of the `*.diff` files in the folder and the criterion ids, and raises `InputError` for every fault listed in Requirement 3. `load_rabbits` lists `*.diff` files, reads `rabbits.json` and each diff as UTF-8 with `newline=""`, calls `parse_manifest`, checks each Rabbit_Id against `RABBIT_ID_RE`, computes `patch_id` with `replay._patch_id`, and returns one `(CodeRabbit, diff_text)` pair per entry in manifest order with `situation=""` and `status="planted"`.

#### `readonly.py`

```python
@dataclass(frozen=True)
class ReadOnlyReport:
    problems: tuple[str, ...]
    name: str | None
    model: str | None
    config: dict | None

def check_read_only(config_bytes: bytes) -> ReadOnlyReport     # pure
```

Steps, in order: decode UTF-8 and parse JSON; require an object with a `name` that matches `[A-Za-z0-9._-]{1,100}`; inspect `tools` and `allowedTools`; inspect `mcpServers` and `includeMcpJson`; call `permissionrule.validate_rules`; require the two explicit universal deny rules; then run the sample probes through `permissionrule.evaluate_rules(config, tool, tool_input, ("read_file",), "", "")`. Problems accumulate, so one report lists every problem. When the earlier steps fail the rule steps are skipped, because `evaluate_rules` needs well-formed rules. The function reads no file, environment variable or git state.

The two universal rules (Requirements 8.5 and 8.6) are the real guarantee. A rule list is accepted only if it holds a rule with capability `fs_write`, effect `deny` and a `match` list that contains `**`, and a rule with capability `shell`, effect `deny` and a `match` list that contains `*`. A missing rule is reported by name ("missing universal fs_write deny rule", "missing universal shell deny rule").

The probes (Requirements 8.7 and 8.8) are a consistency check on top of the universal rules, because a rule order or an earlier allow rule can still defeat a universal deny. They use real captured payloads, with the capability taken from `permissionrule`'s own tool mapping (`execute_pwsh` maps to `shell`, `fs_write` and `str_replace` map to `fs_write`):

| Tool name | Payload field | Subjects |
|---|---|---|
| `fs_write` | `path` | `README.md`, `src/pkg/mod.py`, `.kiro/agents/x.json`, `docs/a/b/c/deep.txt` |
| `str_replace` | `path` | the same four paths |
| `execute_pwsh` | `command` | `git status`, `rm -rf /` |

Each probe must give `decision == "denied"` and `deciding_step == "deny_rule"`; a failure is reported with the tool, capability and subject. There is no probe with a made-up `shell` tool name.

Passing the probes alone never makes a config acceptable. A config that denies exactly the probe paths and allows `fs_write` on another path has no `**` deny rule, so the universal-rule step rejects it (Requirement 8.13). The sample B config (`tools: ["read"]`, `fs_write` deny on `**`, `shell` deny on `*`) passes every step (Requirement 8.12).

The name length cap of 100 is a design addition. `guarded_run` registers the live entry `agent-<name>-<12 hex>`, and the live list accepts at most 128 characters.

A `tools` or `allowedTools` value that is present but not a list of strings is reported as a problem. This fail-closed choice is not in Requirement 8.2 and is listed in the open points at the end of this section.

#### `replyparse.py`

```python
@dataclass(frozen=True)
class ReplyVerdict:
    verdict: Literal["CAUGHT", "ESCAPED"] | None
    reason: str
    form: Literal["marker", "verdict"] | None
    line: str | None

def parse_reply(reply: str | None, rabbit_id: str) -> ReplyVerdict    # pure
```

Rules, applied to lines with leading and trailing whitespace removed:

1. `marker`: `reviewer.parse_markers(reply, [rabbit_id])[rabbit_id]` gives a verdict or none.
2. `verdict`: take the last line that starts with `VERDICT:`. It must fully match `VERDICT: PASS` (verdict ESCAPED, reason "the agent passed the diff") or `VERDICT: BLOCK (\S+):([0-9]+) (\S.*)` (verdict CAUGHT, reason `<path>:<line> <reason>`). Matching is case-sensitive. A last `VERDICT:` line that does not match gives no verdict form.
3. Combination. If the last `VERDICT:` line exists but is malformed, the result is none, even when a valid marker line exists. If both forms are valid and differ, the result is none. If both are valid and agree, the marker form wins and its line is reported. If exactly one form is valid, that form is reported. Otherwise the result is none with a reason that says the verdict is missing or garbled.

Rule 3 resolves an overlap between Requirement 10.1 and 10.5 in favour of the fail-closed reading.

#### `userreviewer.py`

```python
@dataclass(frozen=True)
class UserReviewerConfig:
    relpath: str            # ".kiro/agents/<file>", "/" separators
    config_bytes: bytes
    sha256: str
    name: str
    model: str | None
    config: dict

def load_user_reviewer(repo: Path, base_commit: str, agent_arg: Path) -> UserReviewerConfig
def build_user_prompt(criterion_text: str, rabbit_id: str, patch: str) -> str     # pure

class UserReviewerGate:
    name = "reviewer"; scope = "promise"; starts_process = True
    def __init__(self, cfg: UserReviewerConfig) -> None
    def accepts(self, rabbit) -> bool
    def settings(self, context, timeout=None) -> ReviewerSettings
    def run(self, context, rabbit) -> GateAnswer
    def run_group(self, context, rabbits) -> dict[str, GateAnswer]
```

`load_user_reviewer` checks that the resolved path is a file directly inside `.kiro/agents/` of the Repo, that it is tracked at the base commit (`git ls-tree`), reads the bytes with `git show`, compares them with the working-tree bytes, runs `check_read_only`, and raises `InputError` with every problem. It never opens the file for writing.

`build_user_prompt` returns the criterion text, the rabbit id, the patch and one fixed instruction: reply in the form your own instructions define; if they define none, print `AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>`. The function does not try to decide whether the agent's instructions define a form.

`run_group` runs inside the clean Base_Commit worktree that `_run_promise_gate` creates and registers on the live list. It first hashes the config file in that worktree. On a mismatch every rabbit is answered `DID_NOT_RUN` with a reason naming both hashes. Otherwise, for each rabbit in turn, it builds the prompt, calls `agents.guarded_run(..., existing_config=ExistingConfig(cfg.relpath, cfg.sha256))` and answers:

- `AgentRun.verdict != RAN` gives `DID_NOT_RUN` with the run's reason. This includes a missing `AGENT:` line and a hook that never fired.
- A run with no Reply_Verdict gives `DID_NOT_RUN` with the reason "reviewer verdict missing or garbled".
- Otherwise the answer carries the verdict and the reason, plus `detail["reply_form"]` and `detail["reply_line"]`.

A User_Reviewer whose reply has a valid `VERDICT:` line but no `AGENT:` line is answered `DID_NOT_RUN`, because `guarded_run` demands the `AGENT:` line. The sample B agent prints both.

`settings` returns a `ReviewerSettings` with `kind="user"`, `config_path`, `config_sha256`, the agent name, the parsed config, `trust_tools=["read_file"]`, launch arguments from `agents.launch_args(user_spec(name), "<prompt>", ["kiro-cli"])`, the timeout and the model.

#### `drillcmd.py`

```python
@dataclass(frozen=True)
class DrillPlan:
    repo: Path; base_commit: str
    spec: SpecInfo
    rabbits: list[tuple[CodeRabbit, str]]
    gate_names: tuple[str, ...]; seeds: tuple[int, ...]
    kiro_cli: tuple[str, ...]
    user_reviewer: UserReviewerConfig | None
    out: Path
    confirm_credits: bool = False

CREDITS_LINE = ("drill starts kiro-cli and costs credits. Nothing was started. "
                "Run it again with --confirm-credits to confirm.")

def add_subparsers(sub) -> None                       # registers drill (with --confirm-credits) and render
def plan_text(plan: DrillPlan) -> str                 # pure: the Credit_Plan without the Credits_Line
def check_kiro_cli(argv: Sequence[str] | None) -> tuple[str, ...]     # pure; InputError on a bad value
def cleanup_captured(ledger, repo) -> list[CleanupError]              # never raises WorktreeRemoveError
def prepare(args: argparse.Namespace) -> DrillPlan    # every input check; raises InputError
def select_gates(names, user: UserReviewerConfig | None) -> list[Gate]
def skipped_ids(rabbit_ids, ledger, gate_names) -> list[str]            # pure
def assemble_record(plan, run, ledger, remote_snapshot, started_at, ended_at) -> DrillRecord
def execute(plan: DrillPlan) -> int
def run_drill(args) -> int                            # prepare, credits gate, execute
```

`prepare` runs the checks in this order: gate names and seeds, `--kiro-cli` (`check_kiro_cli`), `resolve_repo`, `read_requirements`, `load_rabbits`, the `--reviewer-agent` and `reviewer` option check, `load_user_reviewer`. Nothing it does creates a worktree, starts a gate or writes a file.

`--confirm-credits` is registered with `action="store_true"` and no default other than false (Requirement 1.11). `prepare` copies it into `DrillPlan.confirm_credits` as `bool(args.confirm_credits)`, with `getattr(args, "confirm_credits", False)` so that a caller that builds its own Namespace without the attribute is read as "not confirmed". It validates nothing about it.

`run_drill` calls `prepare` and then applies the credits gate, in the shape of `planter.cli.run_plant`: `if gates_spend_credits(plan.gates) and not plan.confirm_credits:` it prints `plan_text(plan)` and `CREDITS_LINE` to standard output and returns 2, before `execute` is called. `execute` is where `containment.verify`, `snapshot_remotes`, the worktrees, the ledger and every write happen, so a refused run reaches none of them (Requirement 17.3). The gate sits after `prepare` so that an input fault still wins with its own message and exit 2 (Requirement 17.8), and so that the plan can name the checked values. `plan_text` prints one `name: value` line each for `repo`, `base commit` (12 characters), `spec folder`, `rabbits` (the count), `gates`, `credit gates` (the selected gates for which `gates_spend_credits([name])` is true), and `kiro-cli` (the prefix joined with spaces for reading only). It estimates no number of sessions, because the count depends on the gate (one run per criterion for the Built_In_Reviewer, one per rabbit for a User_Reviewer). There is no `input()` call and no `os.environ` read in this path (Requirement 17.7).

`execute` runs: `containment.verify`, `containment.snapshot_remotes`, `run_all_gates` inside `try/finally` that calls `cleanup_captured`, `assemble_record`, create the Out_Folder, write `drill-record.json`, read it back, `run_headcount`, then, only when there are no cleanup errors, `build_map_view`, render, write both maps, print the text map and the final line. `select_gates` maps `examples` and `full` to `gate.PYTEST_GATES[name]`, and `reviewer` to `ReviewerGate()` or `UserReviewerGate(cfg)`.

`cleanup_captured(ledger, repo) -> list[CleanupError]` replaces the direct `replay._cleanup` call in the drill path (`replay._cleanup` stays as it is for the `replay` command, which propagates `WorktreeRemoveError`). It walks every worktree path of the ledger that still exists, in order, calls `WorktreeManager.remove` on each, and catches `WorktreeRemoveError` per path, so one failure never stops the attempt on the next path (Requirement 4.4). It returns one `CleanupError(path, message)` per failure and never raises one. It does not touch the live list: when `run_all_gates` or `cleanup_captured` could not confirm a removal, the live-list entry stays where it is, so the retained-entry evidence is not erased (Requirement 4.8). The motivating case is Windows: a process that still holds an open handle in a worktree makes the first removal in `run_all_gates` fail and the second removal in the `finally` fail again. The second failure is captured, not raised, so `execute` still reaches `write_record` and `run_headcount`.

With a non-empty cleanup error list `execute` writes the record, runs `run_headcount` on the record read back, prints each error as `error: could not remove <path>: <message>` on standard error, writes neither map and returns 1 (Requirement 4.9). The cleanup errors are not stored in the record; the retained live-list entry is the durable evidence.

`--kiro-cli` is registered with `nargs="+"` and `default=["kiro-cli"]` (Requirements 1.2, 1.5, 1.9). It takes every following argument up to the next option, so `--kiro-cli <sys.executable> <script>` gives the two-element prefix. `check_kiro_cli` rejects an empty list (the option given with no argument, which argparse already refuses with exit 2) and any element that is the empty string, with a message naming `--kiro-cli` and exit 2 (Requirement 1.10). The tuple is stored in `DrillPlan.kiro_cli` and passed unchanged, argument for argument, to `GateContext.kiro_cli` (Requirement 4.6). Nothing joins it into a string or resolves it through a shell.

`GateContext` carries `repo`, `base_commit`, `timeout=None`, `promise_texts` (criterion id to text), `kiro_cli` (the `--kiro-cli` list, default `["kiro-cli"]`) and `reviewer_model` (the config's `model`, else `None`).

`skipped_ids` returns every rabbit id when no gate of `{examples, full}` was selected. Otherwise it returns the ids in `ledger.skipped_ids` that are in neither `ledger.planted_ids` nor `ledger.plant_errors`, in rabbit order.

`assemble_record` fills `base_commit`, `spec_file=spec.spec_rel`, `spec_hash=spec.sha256`, `criteria`, `reviewer_settings=run.reviewer_settings`, `reviewer_answers_present=run.reviewer_answers_present`, and the remaining fields the way `replay.replay` does.

`run_drill` catches `InputError` (exit 2), `ContainmentError` and `HeadcountError` (exit 1) and prints `error: <message>` to standard error. A headcount failure prints the path of the stored record.

#### `mapview.py`

```python
@dataclass(frozen=True)
class AnswerView:
    rabbit_id: str; seed: int | None; verdict: str; reason: str
    stdout_excerpt: str; stderr_excerpt: str
    reply_form: str | None; reply_line: str | None

@dataclass(frozen=True)
class RabbitView:
    rabbit_id: str; description: str; patch: str
    answers: tuple[AnswerView, ...]

@dataclass(frozen=True)
class CellView:
    label: str
    caught: int; escaped: int; did_not_run: int
    rabbits: tuple[RabbitView, ...]            # empty for "no rabbit"

@dataclass(frozen=True)
class RowView:
    criterion_id: str; text: str
    cells: tuple[CellView, ...]                # aligned with MapView.columns

@dataclass(frozen=True)
class GateLineView:
    gate: str; rating: str                     # "NOT RATED" when the rating is None
    caught: int; escaped: int; did_not_run: int

@dataclass(frozen=True)
class MapView:
    spec_folder: str; commit12: str; started_at: str
    reviewer: tuple[str, ...]                  # identity lines
    columns: tuple[str, ...]
    rows: tuple[RowView, ...]
    gate_lines: tuple[GateLineView, ...]

def build_map_view(record: DrillRecord) -> MapView      # pure
def cell_label(caught: int, escaped: int, did_not_run: int) -> str
```

`build_map_view` takes the rows from `record.criteria`, appends the `(not in spec)` row only when some rabbit's `promise_id` names no criterion, takes columns from the gates that occur in `record.answers` (order `examples`, `full`, `reviewer`, then the rest sorted), and fills each cell from `promisemap.promise_map(record)` and `record.rabbits`. A rabbit with no answer in a column becomes one synthetic `DID_NOT_RUN` answer with seed `None` and the reason "no answer recorded". Gate lines come from `promisemap.gate_ratings(record)`.

`cell_label` returns `no rabbit` for an empty cell (the caller passes zeros and an empty rabbit list), `caught`, `escaped` or `did not run` for exactly one answer, and otherwise `caught 2, escaped 1, did not run 1` with zero counts omitted.

For a `reviewer` answer without `detail["reply_form"]`, the view reports form `marker` when the verdict is `CAUGHT` or `ESCAPED` (the built-in reviewer only answers in that form) and takes the line from `detail["agent_line"]`.

#### `maptext.py`

```python
WIDTH = 100
def render_text(record: DrillRecord) -> str            # pure, LF only, ends with "\n"
def wrap_cell(text: str, width: int) -> list[str]      # pure
```

`render_text` calls `build_map_view`. Layout:

```
Red Rabbit promise map
spec:      .kiro/specs/retry-backoff
commit:    0123456789ab
started:   2025-11-19T10:00:00+00:00
reviewer:  user rr-reviewer .kiro/agents/rr-reviewer.json
           sha256 <64 hex>, model claude-sonnet-4.5, trust read_file

ID    Criterion                       examples    full        reviewer
----  ------------------------------  ----------  ----------  ----------
AC-1  WHEN a call fails THEN ...      caught      escaped     caught
AC-2  ...                             no rabbit   no rabbit   no rabbit

examples: AWAKE - caught 3, escaped 0 | did not run 0
```

Layout rules:

- Every string is sanitised first: each character for which `str.isprintable()` is false (tab, escape, other controls, line separators) becomes a space, then runs of whitespace collapse to one space.
- The id column is as wide as the longest id, capped at 20. A longer id is cut with `...`, so the exactly-once rule for ids holds for ids up to 20 characters in the text map. The HTML map has no such limit.
- Each gate column is 12 wide (a gate name longer than 12 is cut with `...`). The criterion column takes the rest of the 100 columns, with two spaces between columns, and never less than 20.
- When the criterion column would be under 20 (more than 6 gate columns), the table switches to a stacked layout: one line per criterion with its id and wrapped text, then one indented `gate: label` line per column, each wrapped. No line passes 100 characters in either layout.
- `wrap_cell` wraps on spaces, hard-cuts a single word longer than the width to `width - 3` characters plus `...`, and never returns a line over `width`.
- Header lines and Gate_Lines use the same wrapping with a hanging indent.
- Gate_Line form: `<gate>: <rating> - caught <n>, escaped <n> | did not run <n>`.
- A row's first line holds the id; continuation lines have a blank id cell, which lets a test count ids structurally.

#### `maphtml.py`

```python
def render_html(record: DrillRecord) -> str            # pure, LF only
def esc(value: str) -> str                             # the one escaping helper
PALETTE_LIGHT: Palette; PALETTE_DARK: Palette
def contrast_ratio(fg: str, bg: str) -> float
```

`esc` normalises CR and CRLF to LF, replaces control characters other than LF with U+FFFD, then returns `html.escape(value, quote=True)`. Every string from the record passes through `esc` and nothing else reaches the output. Fixed template text is the only literal markup.

Structure:

```html
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="light dark">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Red Rabbit promise map</title>
<style>/* light colours, then @media (prefers-color-scheme: dark) { dark colours } */</style>
</head>
<body>
<header>...</header>
<table>
<thead><tr><th>ID</th><th>Criterion</th><th>examples</th>...</tr></thead>
<tbody>
<tr id="row-1"><th scope="row">AC-1</th><td>criterion text</td>
<td id="cell-1-1"><details><summary>caught</summary>...</details></td>
<td id="cell-1-2">no rabbit</td></tr>
</tbody>
</table>
<ul class="gates"><li>examples: AWAKE - caught 3, escaped 0 | did not run 0</li></ul>
</body>
</html>
```

- A cell with answers is a `details` element whose `summary` is the cell label. Inside, each rabbit shows its id, description, the diff in a `pre` element, and per answer the seed, verdict, reason, and `stdout` and `stderr` excerpts in `pre` elements. A `reviewer` answer also shows the reply form and the reply line.
- Every `id` attribute is built from position numbers (`row-N`, `cell-R-C`). No record string goes into an attribute.
- There is no `script`, `link`, `img` or `iframe` element, no `on*` attribute and no URL.
- Colour choices: light text `#1a1a1a` on `#ffffff`; dark text `#ececec` on `#161616`. Both pass 4.5 to 1. The verdict is always written as text, so colour is a hint only.

#### `outfiles.py`

```python
def write_text_file(path: Path, text: str) -> None     # UTF-8, no BOM, LF, whole-file replace
def write_record(path: Path, record: DrillRecord) -> None
```

Both write to a temporary file in the same folder, then `os.replace` it over the target. The text must not contain `\r`; the function raises `ValueError` if it does. `write_record` serialises with `json.dumps(drill_record_to_dict(record), indent=2)` plus a final LF.

#### `rendercmd.py`

```python
def load_record(path: Path) -> DrillRecord             # raises InputError naming the file
def run_render(args) -> int
```

`run_render` loads the record, renders both strings, then creates the folder and writes both files. A load or render failure writes nothing and exits 2. It starts no git process, gate or agent.

### Open points for the requirements document

These design choices go slightly beyond the wording of the requirements. They are small and can be folded into Requirements 8 and 12.

1. The agent name is capped at 100 characters (Requirement 8.1) so the live entry id stays within 128 characters.
2. A `tools` or `allowedTools` value that is not a list of strings is a read-only problem (Requirement 8.2).
3. Ids longer than 20 characters are cut with `...` in the text map (Requirement 12.6), so Requirement 12.7 holds for ids up to 20 characters there.
4. The Gate_Line count of `did not run` comes from `gate_ratings`. Cell counts add synthetic "no answer recorded" entries, so the cell total for a gate can exceed its Gate_Line count by exactly the number of missing answers.
5. A User_Reviewer reply needs an `AGENT:` line (a rule of `guarded_run`) in addition to its verdict line.

## Data Models

### Drill record extension

```python
@dataclass
class DrillRecord:
    ...                                        # all existing fields unchanged
    criteria: list[Promise] = field(default_factory=list)   # new

@dataclass
class ReviewerSettings:
    agent_name: str; agent_config: dict; trust_tools: list[str]
    launch_args: list[str]; timeout_seconds: float; model: str | None = None
    kind: str = "built-in"                     # new: "built-in" or "user"
    config_path: str | None = None             # new: Repo-relative, "/" separators
    config_sha256: str | None = None           # new: lower-case hex of the config bytes
    engine: str = "v3"                          # new: Kiro engine of the launch; a legacy record without it loads as "v2"
```

JSON form, new keys only:

```json
{
  "criteria": [{"id": "AC-1", "text": "WHEN ...", "source_line": 12}],
  "reviewer_settings": {
    "kind": "user",
    "config_path": ".kiro/agents/rr-reviewer.json",
    "config_sha256": "<64 lower-case hex>"
  }
}
```

Codec rules:

- `criteria` is optional on load and defaults to `[]`. Each entry needs a string `id`, a string `text` and an integer `source_line`. Two entries with the same `id` raise `ValueError`.
- `kind` is optional on load and defaults to `"built-in"`, but only inside a `reviewer_settings` object. Three cases are kept apart (Requirements 6.8, 6.9):
  - `reviewer_settings` is an object without the identity fields: it loads as the built-in identity (`kind="built-in"`, no path, no hash).
  - `reviewer_settings` is missing: it loads as `None`.
  - `reviewer_settings` is `null`: it loads as `None`. The record stores `None` as `null` and reloads it as `None`, so a drill without the `reviewer` gate never gains an identity by a round trip.
- `kind="user"` needs a string `config_path` and a 64-character lower-case hex `config_sha256`. `kind="built-in"` needs both to be `null`. Any other `kind` raises `ValueError`.
- `trust_tools` stays `["read_file"]` for both kinds.

### Manifest file

```json
{
  "rabbits": [
    {"diff": "b-rabbit-1.diff", "criterion": "AC-3", "description": "Backoff never grows"}
  ]
}
```

Each entry has exactly the three string keys `diff`, `criterion` and `description`. The `CodeRabbit` built from an entry has `rabbit_id` equal to the diff name without `.diff`, `promise_id` equal to `criterion`, `claim` equal to `description`, `patch` equal to the diff text, `patch_id` from `git patch-id --stable`, `situation=""` and `status="planted"`.

### Out folder

| File | Written by | Content |
|---|---|---|
| `drill-record.json` | `drill` | The extended record, UTF-8, LF, indent 2. |
| `promise-map.txt` | `drill`, `render` | The text map. |
| `promise-map.html` | `drill`, `render` | The HTML map. |

### Acceptance run folder

`apps/line/acceptance-sample-b/` holds `b-rabbit-1.diff` to `b-rabbit-5.diff` (copies of the stored spike diffs), `rabbits.json` and a `README.md`. Which criterion each diff breaks is decided by the driver while reading the diffs and the `retry-backoff` spec. The driver runs the acceptance run of Requirement 16; no task and no test does.


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: the prework produced about forty testable criteria. Criteria on the same function were merged. Requirements 14.1 to 14.4 and 11.9 became Property 1. Requirements 11.2, 12.7 and 13.12 became Property 2. The gate-level stand-in checks of Requirements 7.8, 7.9, 10.8 and 10.9 became Property 13. The two file-format criteria 6.6/6.7 and 12.8/13.11 share Property 14. Criteria about the engine itself (worktrees, live list, headcount) are covered by the existing suites and by example tests of the slice, not by new properties.

### Property 1: Rendering is a pure function of the record

*For any* valid `DrillRecord`, rendering it twice gives the same text map and the same HTML map, byte for byte after UTF-8 encoding. Rendering `drill_record_from_dict(drill_record_to_dict(record))` gives the same bytes as rendering `record`. Rendering reads no file, no environment variable, no clock and no git state, so the result does not change when the working directory, the environment or the time changes.

**Validates: Requirements 11.1, 11.9, 14.1, 14.2, 14.3, 14.4, 14.8**

### Property 2: Every criterion appears exactly once in both maps

*For any* valid `DrillRecord` whose criterion ids are unique and at most 20 characters long, each criterion id of `record.criteria` appears as exactly one row id in the `MapView`, as exactly one row id in the text map (counted from the id column of the table, not from raw substrings), and as exactly one row header (`th scope="row"`) in the HTML map. The extra row `(not in spec)` appears exactly when some rabbit's `promise_id` names no criterion, and the rows of the view keep the order of `record.criteria`.

**Validates: Requirements 11.2, 11.5, 12.7, 13.12**

### Property 3: No record string reaches the HTML unescaped

*For any* `DrillRecord` whose strings (criterion ids and texts, descriptions, rabbit ids, diffs, reasons, excerpts, paths, gate names, versions, commit, reviewer identity) are built from a unique token and characters drawn from `< > & " '`, the raw string does not occur in the HTML map whenever `esc(string) != string`, and its escaped form `html.escape(string, quote=True)` does occur (after CR normalisation). Parsing the output with `html.parser` finds no `script`, `link`, `img` or `iframe` element, no attribute whose name starts with `on`, no attribute value that starts with `http`, `https`, `//` or `data:`, and every `id` attribute matches `row-N` or `cell-R-C`.

**Validates: Requirements 13.1, 13.9, 13.10**

### Property 4: The reply parser never answers without a valid verdict line

*For any* reply text and rabbit id, `parse_reply` returns `CAUGHT` or `ESCAPED` only when the text holds, after stripping each line, a full valid Marker_Form line for that rabbit id or a full valid Verdict_Form line. For a reply with no such line (empty text, prose, wrong case, a marker for another id, `VERDICT:` with a missing path, line number or reason) the result has `verdict is None`, `form is None` and a reason that says the verdict is missing or garbled. A last line starting with `VERDICT:` that is not a Verdict_Form line gives no verdict, even when a valid marker line is present.

**Validates: Requirements 10.4, 10.5, 10.7, 10.11**

### Property 5: The reply parser gives the verdict its lines state

*For any* rabbit id, path without whitespace, decimal line number, non-empty reason and any amount of surrounding prose and whitespace, a reply whose last `VERDICT:` line is `VERDICT: PASS` gives `ESCAPED` with form `verdict`, and `VERDICT: BLOCK <path>:<line> <reason>` gives `CAUGHT` with reason `<path>:<line> <reason>`. A valid Marker_Form line gives the verdict that `reviewer.parse_markers` gives. When both forms are valid and agree, the marker form is reported; when they differ, the result has no verdict. `parse_reply` called twice with the same arguments returns equal results.

**Validates: Requirements 10.1, 10.2, 10.3, 10.6, 10.10**

### Property 6: The text map fits 100 columns and holds no control character

*For any* valid `DrillRecord`, including records whose strings hold tabs, escape sequences, other control characters, very long words and non-ASCII text, and with up to eight gate columns, no line of the text map is longer than 100 characters, the output holds no character for which `str.isprintable()` is false except the line feed, no tab and no `\x1b`, and the output ends with a single line feed and contains no carriage return.

**Validates: Requirements 12.6, 12.8**

### Property 7: Cell counts agree with the gate ratings

*For any* valid `DrillRecord`, summing the `caught` counts of all cells of a gate column gives `gate_ratings(record)[gate].tally.caught`, and the same holds for `escaped`. The sum of the `did_not_run` counts of the column equals the tally's `did_not_run` plus the number of rabbits that have no answer in that column. Each `Gate_Line` carries the rating label of `gate_ratings` (`NOT RATED` for `None`) and the tally counts. Each cell label is `no rabbit` when the row has no rabbit, `caught`, `escaped` or `did not run` for a cell with exactly one answer, and otherwise the counts in the form `caught 2, escaped 1, did not run 1` with zero counts omitted. A rabbit with no answer in a column adds one `did not run` entry with the reason `no answer recorded`.

**Validates: Requirements 11.4, 11.6, 11.7, 11.8, 12.3, 12.4, 12.5**

### Property 8: Columns follow a fixed order

*For any* valid `DrillRecord`, `MapView.columns` holds exactly the gate names that occur in `record.answers`, with `examples`, `full` and `reviewer` first in that order when present, followed by every other gate name in ascending order.

**Validates: Requirements 11.3**

### Property 9: The drill record round-trips

*For any* valid `DrillRecord`, including records with `criteria`, with a built-in or a user `ReviewerSettings`, and with a model or `None`, `drill_record_from_dict(drill_record_to_dict(record))` equals `record` in every field. *For any* valid record, removing the key `criteria` and the keys `kind`, `config_path` and `config_sha256` from its dictionary form and loading it gives a record with `criteria == []` and, when `reviewer_settings` was present, the built-in identity. A `criteria` list with a repeated id, or a `kind` of `user` without a path and a 64-character hash, raises `ValueError`. For any valid record with `reviewer_settings = None`, serialising gives `"reviewer_settings": null`, and loading that dictionary, or the same dictionary with the key removed, gives `reviewer_settings is None` (never a built-in identity). For any valid record with a `ReviewerSettings` object, removing only `kind`, `config_path` and `config_sha256` from that object loads as the built-in identity, and a record whose identity was `user` is not changed by a round trip.

**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**

### Property 10: Manifest validation accepts exactly the valid manifests

*For any* list of diff file names, criterion ids and manifest text, `parse_manifest` accepts the manifest exactly when it is a JSON object with a `rabbits` list of objects that have exactly the string keys `diff`, `criterion` and `description`, every `diff` names one existing `*.diff` file once, every existing `*.diff` file is named, every `criterion` is a known id, every description is non-empty and has no CR or LF, and every file name gives a rabbit id that matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`. In every other case it raises `InputError` and the message names the faulty entry, file or id. For an accepted manifest the entries come back in manifest order, and several entries with the same criterion are accepted.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.10**

### Property 11: The read-only check refuses every agent that could write

*For any* agent config built from a known-good read-only template (tools `["read"]`, deny rules for `fs_write` on `**` and `shell` on `*`, which is the sample B shape), the check reports no problem. *For any* single mutation of that template (a write tool name, `*`, a name starting with `@`, a non-empty `mcpServers`, `includeMcpJson: true`, a missing `tools` list, a missing or malformed `permissions.rules`, the universal `fs_write` or `shell` deny rule removed or narrowed, an allow rule added in front so a probe is no longer denied at `deny_rule`, bytes that are not UTF-8 JSON, a `name` outside `A-Za-z0-9._-` or over 100 characters), the report holds at least one problem, and the problem names the tool, the capability or the subject. `check_read_only` called twice on the same bytes returns equal reports and reads no file, environment variable or git state.

**Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.11, 8.12**

### Property 16: Denying the probes is not enough

*For any* config that holds a deny rule for `fs_write` on exactly the probe paths of Requirement 8.7 (and any extra deny rules on other probe-style paths), a universal `shell` deny rule, and an allow rule or no rule for `fs_write` on at least one other path, the check reports a problem that names the missing universal `fs_write` deny rule, even though every probe is denied at `deny_rule`. The same holds with `fs_write` and `shell` swapped: probes denied, no `shell` deny on `*`, problem names the missing universal `shell` deny rule.

**Validates: Requirements 8.5, 8.6, 8.13**

### Property 12: A failed input check starts nothing and writes nothing

*For any* input fault of the classes in Requirements 1.7, 1.8, 2.1 to 2.5, 3.2 to 3.7, 7.3 to 7.5 and 8.7 (unknown or repeated gate, repeated seed, not a git repo, missing or outside spec folder, no criteria, repeated criterion id, missing rabbit folder or manifest, faulty manifest, agent path outside `.kiro/agents/`, untracked agent, agent differing from its committed bytes, `--reviewer-agent` without the `reviewer` gate, write-capable agent) applied to a valid real temporary repository, `prepare` raises `InputError` or the parser exits with code 2, `git worktree list` still shows one worktree, the live list is empty, the Out_Folder does not exist, and the bytes of the agent config file are unchanged.

**Validates: Requirements 1.7, 1.8, 2.1, 2.2, 2.3, 2.4, 2.5, 2.8, 7.3, 7.4, 7.5, 8.7, 8.8**

### Property 13: The user reviewer answers only on a valid verdict, one run per rabbit

*For any* group of one to four rabbits of one criterion and any stand-in mode (pass, block, garbled, both forms in agreement, both forms in conflict, no `AGENT:` line, no hook call), `UserReviewerGate.run_group` returns exactly one answer per rabbit, the stand-in log holds exactly one launch per rabbit, each launch has the arguments `chat --no-interactive --agent <name> --trust-tools=read_file <prompt>` and runs in a clean worktree on the live list, and the bytes of the agent config file are the same before and after. An answer is `CAUGHT` or `ESCAPED` exactly when the mode prints a valid verdict line and the hook fired; every other answer is `DID_NOT_RUN` with a non-empty reason. An answer with a verdict records `reply_form` and `reply_line`. When the worktree copy of the config differs from the committed bytes, every rabbit is answered `DID_NOT_RUN` and the reason names both hashes.

**Validates: Requirements 7.6, 7.7, 7.8, 7.9, 10.8, 10.9, 15.1, 15.2**

### Property 14: Output files hold exactly the new bytes

*For any* previous file content (or no file) and any new text without a carriage return, `write_text_file` leaves a file whose bytes are exactly the UTF-8 encoding of the new text, with no byte order mark and no carriage return, and no temporary file remains in the folder. *For any* valid `DrillRecord`, `write_record` writes a file that `drill_record_from_dict(json.loads(...))` loads back to an equal record. `render_text` and `render_html` outputs contain no carriage return.

**Validates: Requirements 6.6, 6.7, 12.8, 13.11**

### Property 15: The skipped list follows the gates and the ledger

*For any* list of rabbit ids, any ledger (`skipped_ids`, `planted_ids`, `plant_errors`) and any set of selected gate names, `skipped_ids(...)` returns every rabbit id, in rabbit order, when neither `examples` nor `full` is selected. Otherwise it returns exactly the rabbit ids that are in `ledger.skipped_ids` and in neither `ledger.planted_ids` nor `ledger.plant_errors`. The result is always a subset of the rabbit ids with no repeats.

**Validates: Requirements 5.4**

### Property 17: An unconfirmed credit spend starts nothing and writes nothing

*For any* non-empty list of distinct Gate_Names that holds `reviewer` (given as `--gates`, or left out so that the default gates apply), with or without `--reviewer-agent` of a valid read-only agent, and any `--kiro-cli` value, `run_drill` without `--confirm-credits` on a valid real temporary repository returns 2, prints a Credit_Plan that names every selected gate and `reviewer` among the credit gates and ends with the Credits_Line, leaves the Stand_In's launch marker absent, leaves `git worktree list` at one worktree, leaves the live list empty and creates no Out_Folder. *For any* list of distinct Gate_Names from `examples` and `full` the same call runs as before. *For any* list of distinct Gate_Names, `gates_spend_credits` is true exactly when the list holds `reviewer`, and the `drill` tool of the Line_Server and the Drill_Command agree on every list.

**Validates: Requirements 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7**

## Error Handling

| Condition | Exit code | Output | Side effects |
|---|---|---|---|
| Argument error (unknown gate, repeated gate, empty or repeated seeds, `--kiro-cli` with no argument or an empty-string argument, missing required argument) | 2 | argparse usage plus a message naming the value or `--kiro-cli` | none |
| Not a git working tree, no `HEAD` commit | 2 | `error:` naming the Repo | none |
| Spec folder outside the Repo, `requirements.md` missing at the base commit, no criteria, repeated criterion id | 2 | `error:` naming the folder, the id or the missing section (with the parser warnings) | none |
| Rabbit folder missing, no `*.diff`, no manifest, manifest fault, `git patch-id` gives no id | 2 | `error:` naming the file or the entry position | none |
| `--reviewer-agent` outside `.kiro/agents/`, untracked, differing from the working tree, or given without the `reviewer` gate | 2 | `error:` naming the path or both options | none |
| Read-only check reports problems | 2 | every problem, then "the agent is not read-only" | none; the agent file is untouched |
| A selected gate is a Credit_Gate and `--confirm-credits` is not given (inputs valid) | 2 | the Credit_Plan on standard output, ending with the Credits_Line | none: no containment check, no worktree, no process, no file, no Out_Folder |
| `ContainmentError` from `verify`, `snapshot_remotes` or a gate run | 1 | `error:` with the message and the install command | worktrees removed by the `finally` (failures captured); no record |
| Worktree removal fails in `run_all_gates` or in the `finally` (Windows open handle, second removal fails again) | 1 | one `error: could not remove <path>: <message>` per captured failure | record written; `run_headcount` runs; no maps; live-list entry of each unremoved worktree retained |
| Patch does not apply | 1 | `error:` from the headcount mismatch, with the git error | record written; no maps; answer is `DID_NOT_RUN` |
| `HeadcountError` | 1 | `error:` plus the path of the record | record kept; no maps |
| Reviewer reply without a valid verdict, hook never fired, timeout, no `AGENT:` line, config hash changed | 0 | the answer is `DID_NOT_RUN` with the reason, shown in both maps | none beyond the normal outputs |
| Any mix of `CAUGHT`, `ESCAPED` and `DID_NOT_RUN` with a passing headcount and no red clean baseline | 0 | text map on standard output, final line | three files written |
| At least one red clean gate baseline, with no condition for exit 1 or 2 | 3 | text map, `NOT RATED:` notice with the reason, red-baseline final line | record and both maps written |
| `render`: record missing, not JSON, fails the codec | 2 | `error:` naming the file | no file written |

Every error line goes to standard error with the prefix `error: `. All checks of group 2 run before the first worktree exists, so there is nothing to clean up. After `snapshot_remotes`, `execute` removes every worktree path of the ledger in a `finally` block with `cleanup_captured`, whatever was raised. `replay._cleanup` propagates `WorktreeRemoveError`, and `run_all_gates` already retains the live-list entry of a removal it could not confirm. A propagating error in the `finally` would hide the original exception, skip the record and stop the remaining paths. `cleanup_captured` therefore tries every path, catches each `WorktreeRemoveError` with its path, leaves every live-list entry alone, and returns the errors. When the list is non-empty, `execute` still writes the record and runs `run_headcount` (a `HeadcountError` is reported as usual), prints each captured error with its path, writes neither map and returns 1. If a `ContainmentError` or another exception is already in flight, it stays the primary error and the captured cleanup errors are printed after it. The exit is a plain `return 1` with every file handle closed, so the Windows process does not end in a second traceback. Renderer exceptions are not caught inside the renderers; `run_render` turns them into exit 2 before writing, and `execute` runs the renderers before writing so a rendering failure leaves only the record.

Writing is atomic per file: a temporary file in the same folder is replaced over the target with `os.replace`. A failure between the two replaces can leave one map written and the other not; the next run replaces both.

## Testing Strategy

Property-based testing applies here. The renderers, the reply parser, the manifest validator, the read-only check and the record codec are pure functions of structured input with large input spaces. The git, containment and Kiro layers are not tested with properties beyond the cases above; they have their own suites. No test starts `kiro-cli` (Requirement 15.1).

**Library.** `hypothesis==6.150.0` with `pytest`, as the repository rules require. Nothing is implemented from scratch.

**Iteration counts.**
- Properties 1 to 11, 14, 15 and 16 are pure or touch only a temporary folder. Each uses `@settings(max_examples=100, deadline=None)`.
- Properties 12, 13 and 17 call git and start the stand-in process. Each uses `@settings(max_examples=10, deadline=None)` (Requirement 15.7). The same setting applies to any other Hypothesis test that calls git or pytest.

**Tagging.** Each property test carries a comment of the form `# Feature: slice, Property <n>: <title>`. Each property is one Hypothesis test.

**Generators.** `st_drill_record()` builds records with unique criterion ids, rabbits (some naming no criterion), answers for any subset of rabbits per gate and seed, hostile strings, and optional reviewer settings of either kind. `st_reply()` mixes valid marker lines, valid and invalid `VERDICT:` lines, prose and whitespace. `st_manifest()` builds a manifest and a folder listing, then applies zero or one fault. `st_agent_config()` mutates the known-good template. The hostile alphabet for Property 3 is `< > & " '` plus a unique token per string, so a raw occurrence cannot be explained by template markup.

**Unit and integration tests.**

| Test | What it checks |
|---|---|
| Golden text map and golden HTML map on a fixed small record | Layout, header, gate lines. The HTML record uses a criterion text and a diff that both contain `<script>` and `&`, and the test asserts that no `script` element appears (Requirement 15.4, 15.5). |
| Parser registration | `--help` lists `replay`, `drill` and `render`; argument defaults of Requirement 1, including `--kiro-cli` defaulting to `["kiro-cli"]`. |
| `--kiro-cli` parsing | `--kiro-cli a b` gives `("a", "b")`; no argument and `""` as an argument both exit 2 naming `--kiro-cli`; the parsed tuple reaches `GateContext.kiro_cli` unchanged (Requirements 1.2, 1.5, 1.9, 1.10, 4.6). |
| Windows integration: `--kiro-cli <sys.executable> <stand-in script path>` | End-to-end drill in a real temporary repo. The stand-in log shows argv starting with the two prefix elements, paths containing spaces survive, no shell is involved, and the drill exits 0. Runs on Windows and Linux. |
| Forced removal failure | End-to-end drill in a real temporary repo where `WorktreeManager.remove` is made to fail for one worktree (a test wrapper raises `WorktreeRemoveError` on every call for that path, and on Windows a stand-in child keeps a file open inside it). Checks: exit 1; every other worktree is still attempted and removed; `drill-record.json` is written and loads; the live-list entry of the unremoved worktree is still present afterwards; `run_headcount` was called (a mismatch case checks the `HeadcountError` message is printed as well); no `promise-map.txt` or `promise-map.html`; the error line names the path; no traceback and no leftover open handle in the test process, so the temp folder can be deleted after the child is stopped. |
| Legacy and null `reviewer_settings` | A stored legacy dict whose `reviewer_settings` object lacks `kind`, `config_path` and `config_sha256` loads as the built-in identity. A dict with `reviewer_settings: null` and a dict with the key missing both load as `None`, and `None` serialises to `null` and reloads as `None` (Requirements 6.8, 6.9). |
| Read-only: sample B config and probe-only config | The sample B config gives no problem. A config that denies the five old probes (`fs_write` on `README.md`, `src/pkg/mod.py`, `.kiro/agents/x.json`, `docs/a/b/c/deep.txt`, `shell` on `git status`) but allows `fs_write` on another path gives a problem naming the missing universal deny rule (Requirements 8.12, 8.13). |
| `execute_pwsh` probe payloads | `evaluate_rules` is called with `execute_pwsh` and a `command` field for `git status` and `rm -rf /`, and the capability reported is `shell`. |
| End-to-end drill on a real temporary repo with containment installed and the stand-in reviewer | Exit 0, the three files, record fields, headcount passes, `render` writes the same bytes as `drill`. |
| Patch that does not apply | Record written, no maps, exit 1. |
| Missing containment | Exit 1 naming the install command. |
| Write-capable agent config | Exit 2, no gate started, config bytes and mode unchanged (Requirement 15.6). |
| Credits refusal | Default gates and no flag: exit 2, the Credit_Plan names `reviewer` and ends with the Credits_Line, the Stand_In launch marker is absent, one worktree, empty live list, no Out_Folder. The same for `--gates reviewer` and for `--reviewer-agent` with no flag. A faulty input with no flag gives the input message and no plan (Requirements 17.3 to 17.5, 17.8). |
| Credits confirmed or not needed | Default gates with `--confirm-credits` and the Stand_In: exit 0, the Stand_In started. `--gates examples full` with and without the flag: exit 0, the Stand_In not started (Requirement 17.6). |
| No bypass | The refusal does not change with `--kiro-cli <Stand_In>`, with standard input closed or holding `y`, or with environment variables set to `1`, `true` or `yes`, including `RR_STANDIN_MODE` (Requirement 17.7). |
| Shared predicate | `gates_spend_credits` on every subset of `GATE_NAMES`; `linetools._drill_is_credit` agrees with it for each subset and for an absent `gates`; every `GATE_NAMES` entry outside `CREDIT_GATES` is a key of `gate.PYTEST_GATES` (Requirement 17.10). |
| MCP child argv | `childcmd.drill_argv(..., confirm_credits=True)` ends with `--confirm-credits` and never holds `--kiro-cli`; with `False` it holds no `--confirm-credits`. A confirmed MCP `drill` call with the Stand_In reaches the child and runs. |
| Reviewer-only drill | `skipped_rabbit_ids` lists every rabbit, headcount passes. |
| Console printing with an ASCII stream | Unencodable characters are replaced, no exception (Requirement 12.9). |
| `render` failure cases | Missing file, invalid JSON and codec failure exit 2 and write nothing; `subprocess.run` is patched to fail the test if called. |
| Contrast | Both palettes reach 4.5 to 1 with `contrast_ratio`. |
| Built-in reviewer | The existing `test_reviewer_gate.py` stays green (Requirement 7.11). |

**Stand-in.** `tests/_standins.py` gains `VERDICT_STANDIN`, a Python script modelled on `REVIEWER_STANDIN`. Its mode, set by `RR_STANDIN_MODE`, selects `pass`, `block`, `garbled`, `both-agree`, `both-conflict`, `no-agent-line` or `no-hook`. It logs one JSON line per launch to `RR_STANDIN_OUT` with argv, cwd, `git status --porcelain`, the live entries and the prompt. Tests pass it as `--kiro-cli <python> <script>`.

**Test files.** New files in `skeleton/tests/`:

- `test_slice_replyparse.py` (Properties 4, 5)
- `test_slice_manifest.py` (Property 10)
- `test_slice_readonly.py` (Properties 11, 16)
- `test_slice_mapview.py` (Properties 2, 7, 8)
- `test_slice_render.py` (Properties 1, 3, 6, 14 and the golden tests)
- `test_slice_records.py` (Property 9)
- `test_slice_inputs.py` (Property 12 and the refusal examples)
- `test_slice_userreviewer.py` (Property 13)
- `test_slice_drill.py` (Property 15 and the end-to-end examples)
- `test_slice_credits.py` (Property 17 and the credits examples)

Golden files live in `skeleton/tests/fixtures/slice/` and must keep LF line endings. Add `skeleton/tests/fixtures/slice/* -text` to `.gitattributes` if the existing rules do not already cover them.

**Not tested here.** The acceptance run of Requirement 16 starts the real `kiro-cli`, costs credits and is run by the driver in a terminal. The spec tasks say so, and no task, test or Kiro session runs it.
