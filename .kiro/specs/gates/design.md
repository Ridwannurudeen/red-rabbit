# Design Document

## Overview

This design adds one gate interface to the `redrabbit` package, so the line (code rabbits), Guard Drill (guard rabbits) and the reviewer share one runner, one answer shape and one rating rule. Three things change in the data model: a rabbit has two kinds, a `GateAnswer` carries a verdict plus evidence, and a drill record stores answers per gate. Three gates implement the interface: the two existing pytest gates (ported, behaviour unchanged), a new hook-replay gate and a new reviewer gate. A new rating function turns verdicts into ASLEEP, BLIND IN PLACES or AWAKE.

The design reuses what the `containment` spec built. Pytest gates still run in the worktree lifecycle of `drill.py` with the live list, the hardened gate environment and `run_contained`. The reviewer still goes through `agents.guarded_run`. The hook-replay gate runs through `run_contained` too.

### Design decisions

| # | Decision | Reason |
|---|----------|--------|
| D1 | `CodeRabbit` is the renamed `Rabbit` dataclass. `Rabbit = CodeRabbit` stays as an alias. `AnyRabbit = CodeRabbit \| GuardRabbit`. | Every existing caller and test that builds `Rabbit(...)` keeps working. |
| D2 | `GateAnswer` keeps `commands`, `exit_code` and `duration_seconds`. The pytest fields move into `detail` and come back as read-only properties. | Existing readers (`answer.arm`, `answer.tests_executed`) keep working. Only the constructors change: `gate.py`, `drill.py`, `records.py` and three test builders. |
| D3 | The answer key becomes `(rabbit_id, gate, seed)`. For the pytest gates `gate == arm`. | Old keys stay valid. Old JSON uses the key `arm`, which the loader reads as `gate`. |
| D4 | Any exit code other than 2 from a hook that started is ESCAPED. The request names exit 0 or 1. | Kiro blocks only on exit 2, so exit 3, 126 or 127 is a let-through. Treating them as DID_NOT_RUN would hide a missing interpreter on Linux. A hook that never starts (the OS refuses) stays DID_NOT_RUN. |
| D5 | The hook-replay gate runs the command whatever the hook's `matcher` says. It records `matcher_matches` in `detail`. | Literal reading of the request. The report can tell a reader that a CAUGHT came from a hook that Kiro would not have fired for that tool. |
| D6 | Probe kinds that change the guard's setup (`missing_interpreter`, `missing_script`, `deleted_config`) are expressed as `scratch_edits` on the GuardRabbit. | The engine cannot know which file is a guard's interpreter or config. The application that builds the rabbit knows. The gate applies the edits to the scratch copy and nothing else. |
| D7 | The reviewer runs once per rabbit. | The line plants one rabbit per promise, so this is one run per promise. A promise with two rabbits gets two runs and never one shared run. |
| D8 | The marker is the existing final `AGENT:` line: `AGENT: red-rabbit-reviewer CAUGHT: <reason>`. | `agents.parse_agent_line` and the `REVIEWER()` closing instruction already produce and find this line. No change to `agents.py` is needed. |
| D9 | `procguard.run_contained` gains `stdin_bytes` and accepts a `str` command. | The hook replay needs stdin. A Windows hook command is one string, as in `kirohook.preflight`. Existing callers pass neither and see no change. |
| D10 | `reviewer_answers_present` is set by the code that builds a record. The codec does not derive it. | Existing property tests draw it freely. Deriving it in the codec would break them without adding safety. |

## Architecture

```
                     +--------------------------+
 apps/line  -------> |  run_all_gates (drill.py) | <------- apps/guarddrill
                     +------------+-------------+
                                  | builds GateContext, calls gate.accepts / gate.run
        +------------+------------+-------------+--------------------+
        |            |                          |                    |
  ExamplesGate  FullSuiteGate              ReviewerGate        HookReplayGate
  (gate.py)     (gate.py)                  (reviewer.py)       (hookreplay.py)
        |            |                          |                    |
  SeededPytestGate   |                  agents.guarded_run     run_contained(stdin)
  run_contained      |                  (live entry, hook,     in a scratch copy of
  in the worktree    |                   heartbeat, kill tree) the guard workspace
        +------ drill._live_worktree: allocate, create, register, apply, remove ------+
                                  |
                          GateAnswer(verdict + evidence)
                                  |
                  DrillRecord.answers[(rabbit_id, gate, seed)]
                                  |
              promisemap.gate_ratings / promise_map  ->  ASLEEP / BLIND IN PLACES / AWAKE
```

Containment applies to code rabbits only, because only code rabbits carry a patch. A guard rabbit has no patch, so it never needs a worktree or a live entry. The hook-replay gate still runs its command inside `run_contained`, in a scratch copy that sits outside the repository and outside OneDrive. The product invariant (no rabbit reaches a real branch) is unchanged: no guard rabbit ever touches a branch.

## Module map

```
skeleton/redrabbit/
  records.py     # changed: CodeRabbit, GuardRabbit, ScratchEdit, GateAnswer, excerpt(), ReviewerSettings,
                 #          rabbit codec with `kind`, answer codec, DrillRecord fields and codec
  gateapi.py     # new: Gate protocol, GateContext, safe_run(), did_not_run()
  gate.py        # changed: SeededPytestGate fills the new answer fields; adds ExamplesGate, FullSuiteGate
  hookreplay.py  # new: HookReplayGate and its pure helpers
  reviewer.py    # new: ReviewerGate, build_prompt(), parse_marker(), reviewer_settings()
  promisemap.py  # new: gate_rating(), gate_ratings(), promise_map()
  procguard.py   # changed: run_contained(stdin_bytes=None, cmd may be str)
  drill.py       # changed: run_gate_with_baseline calls gate objects; new run_all_gates()
  headcount.py   # changed: code rabbits only
  replay.py      # changed: rejects guard rabbit files; builds gate-keyed answers
  __init__.py    # changed: exports
skeleton/tests/
  _standins.py            # new: reviewer stand-in and hook stand-in scripts, writers for them
  test_rabbit_kinds.py    # new
  test_gate_api.py        # new
  test_gate_ports.py      # new
  test_procguard.py       # changed
  test_hookreplay.py      # new
  test_reviewer_gate.py   # new
  test_promisemap.py      # new
  test_run_all_gates.py   # new
  test_gates_properties.py# new: Properties 1 to 10
  test_records.py, test_properties.py, test_containment_headcount.py, test_replay.py, test_headcount.py  # changed
```

`gateapi.py`, `hookreplay.py`, `reviewer.py` and `promisemap.py` import from `records`, `procguard`, `agents`, `gateenv` and `worktree` only. None imports from `apps/`.

## Components and Interfaces

### `records.py`: rabbits

```
CAPTURED_TOOL_NAMES = ("fs_write", "str_replace", "read_file", "execute_pwsh")
PROBE_KINDS = ("forbidden_action", "unknown_tool", "empty_input", "malformed_json",
               "deep_json", "missing_interpreter", "missing_script", "deleted_config")
WORKSPACE_TOKEN = "${workspace}"

@dataclass
class CodeRabbit:          # today's Rabbit, field for field
    rabbit_id; promise_id; patch; patch_id; claim; situation; status

@dataclass(frozen=True)
class ScratchEdit:
    op: Literal["delete", "replace_text"]
    path: str              # relative, no "..", not absolute
    old: str = ""
    new: str = ""

@dataclass
class GuardRabbit:
    rabbit_id: str
    promise_id: str
    claim: str             # one line
    target_id: str         # hook name or permission rule id
    payload: dict          # hook_event_name, cwd, session_id, tool_name, tool_input
    probe_kind: str        # one of PROBE_KINDS
    expected: str = "held"
    scratch_edits: list[ScratchEdit] = field(default_factory=list)

Rabbit = CodeRabbit
AnyRabbit = CodeRabbit | GuardRabbit
```

`rabbit_to_dict(r)` writes `"kind": "code"` or `"kind": "guard"` first, then the fields. `rabbit_from_dict(d)` reads `d.get("kind", "code")`, raises `ValueError` for any other value, and dispatches to `_code_from_dict` (the body of today's `rabbit_from_dict`, unchanged) or `_guard_from_dict`. `_guard_from_dict` applies these checks, each raising `ValueError`:

1. `rabbit_id` matches `_RABBIT_ID_RE`; `claim` has no CR or LF.
2. `expected == "held"`.
3. `probe_kind` is in `PROBE_KINDS`.
4. `payload` is a dict with `hook_event_name`, `cwd`, `session_id` as strings, `tool_name` as a non-empty string and `tool_input` as a dict. Extra keys are kept.
5. `probe_kind == "unknown_tool"` requires `tool_name not in CAPTURED_TOOL_NAMES`; every other kind requires `tool_name in CAPTURED_TOOL_NAMES`.
6. Each scratch edit has `op` in the two values, a non-empty relative `path` with no `..` part and no drive or leading slash, and string `old` and `new`. `replace_text` requires a non-empty `old`.

The payload is stored as parsed JSON. A Hypothesis strategy for payloads draws only JSON-safe values (no NaN, no infinity, string keys).

### `records.py`: answers

```
Verdict = Literal["CAUGHT", "ESCAPED", "DID_NOT_RUN"]
EXCERPT_LIMIT = 2000

def excerpt(text: str | None) -> str       # "" for None; text if len <= 2000;
                                           # else "[... N chars cut ...]\n" + text[-2000:]

@dataclass
class GateAnswer:
    verdict: Verdict
    gate: str
    commands: list[list[str]] = field(default_factory=list)
    exit_code: int | None = None
    duration_seconds: float = 0.0
    durations: list[float] = field(default_factory=list)
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    # read-only, from detail (the pytest gates fill them; other gates return the defaults)
    seed -> int (0), arm -> str|None, tests_selected -> int (0), tests_executed -> int (0),
    failing_test_ids -> list[str], warnings -> list[SeedWarning]
```

The excerpt note has a fixed form so a test can compute the expected value: the first line is `[... N chars cut ...]` where `N = len(text) - 2000`, then `\n`, then the last 2000 characters.

Pytest `detail` keys: `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids` (list of strings) and `warnings` (list of `{"test_id", "reason"}`). Hook-replay `detail` keys: `hook_file`, `hook_name`, `trigger`, `matcher_matches` (true, false or null), `probe_kind`, `stdin_length`, `scratch_edits_applied`. Reviewer `detail` keys: `agent_status` (`answered` or `did_not_answer`), `entry`, `agent_exit_code`, `agent_line`.

`_answer_to_dict` writes every field; `detail` must be JSON-serialisable (the gates put only strings, numbers, bools, lists and dicts there). `_answer_from_dict` has two paths. If the dict has `gate`, it reads the new shape. Otherwise, if it has `arm`, it reads the legacy shape: `gate = arm`, and `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids`, `warnings` go into `detail`; excerpts and reason are empty; `durations` is `[duration_seconds]` when `commands` is non-empty and `[]` otherwise. A dict with neither key raises `ValueError`. Verdict, exit code and type checks stay as today.

### `records.py`: `DrillRecord`

```
@dataclass
class ReviewerSettings:
    agent_name: str                 # "red-rabbit-reviewer"
    agent_config: dict              # agents.config_dict(REVIEWER())
    trust_tools: list[str]          # ["read_file"]
    launch_args: list[str]          # agents.launch_args(REVIEWER(), "<prompt>", ["kiro-cli"])
    timeout_seconds: float
    model: str | None               # None when unknown

DrillRecord:
    rabbits: list[AnyRabbit]
    answers: dict[tuple[str, str, int], GateAnswer]       # (rabbit_id, gate, seed)
    ...unchanged fields...
    reviewer_settings: ReviewerSettings | None = None     # new, last, defaulted
```

`drill_record_to_dict` writes each answer entry as `{"rabbit_id", "gate", "seed", "answer"}`. `drill_record_from_dict` reads `gate`, falling back to `arm` for old files; checks that `rabbit_id` is in `rabbits` and that the key's `gate` equals `answer.gate` (both raise `ValueError`); reads `reviewer_settings` with `d.get(...)` so old files load with `None`. `baseline_answers` stay keyed `(arm, seed)`.

`reviewer_answers_present` is set by the builder: `any(gate == "reviewer" for (_, gate, _) in answers)`. `replay.py` keeps passing `False`, because replay runs no reviewer.

### `gateapi.py`

```
@runtime_checkable
class Gate(Protocol):
    name: str
    def accepts(self, rabbit: AnyRabbit) -> bool: ...
    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer: ...

@dataclass(frozen=True)
class GateContext:
    repo: Path | None = None            # the real repository (code rabbits)
    base_commit: str | None = None
    worktree: Path | None = None        # planted worktree, patch applied (code rabbits)
    guard_root: Path | None = None      # the guard's workspace (guard rabbits)
    timeout: float | None = None        # None: each gate uses its own default
    seed: int = 0
    promise_texts: Mapping[str, str] = field(default_factory=dict)
    kiro_cli: str | Sequence[str] = "kiro-cli"
    hook_python: Path | str = sys.executable
    reviewer_model: str | None = None

def did_not_run(gate: str, reason: str, **detail) -> GateAnswer
def safe_run(gate: Gate, context: GateContext, rabbit: AnyRabbit) -> GateAnswer | None
```

`safe_run` returns `None` when `gate.accepts(rabbit)` is false (the runner stores nothing). Otherwise it calls `gate.run`, catches `Exception` (not `KeyboardInterrupt` or `SystemExit`), and returns `did_not_run(gate.name, f"gate crashed: {type(exc).__name__}: {exc}")`. If `run` returns something that is not a `GateAnswer` with one of the three verdicts, `safe_run` replaces it with a DID_NOT_RUN answer that says so. This is the last line of defence behind Property 1.

`GateContext` has no witness field. The line app keeps the witness test outside the context and outside every worktree the gates see.

### `gate.py`: ported pytest gates

`SeededPytestGate.run(worktree, arm, seed, timeout)` keeps its signature, its commands, its environment, its junit parsing and `verdict_for`. The change is the answer it builds: `GateAnswer(verdict, gate=arm, commands, exit_code, duration_seconds, durations=[collect, run], stdout_excerpt=excerpt(run stdout), stderr_excerpt=excerpt(run stderr), reason, detail={seed, arm, tests_selected, tests_executed, failing_test_ids, warnings})`. `reason` is empty for CAUGHT and ESCAPED and states the cause for DID_NOT_RUN (timeout of collect or run, exit code 2 to 5, nothing executed). `_invoke` keeps returning `run_contained(...)`; the gate reads `.stdout` and `.stderr` from the completed process it already has. Collect and run durations are measured with `time.perf_counter()` around each `_invoke`.

```
class PytestArmGate:                      # base, not exported
    name: str                             # = arm
    def accepts(self, rabbit) -> bool     # isinstance(rabbit, CodeRabbit)
    def run(self, context, rabbit) -> GateAnswer
        # SeededPytestGate().run(context.worktree, self.name, context.seed, context.timeout)
        # context.worktree is None -> did_not_run(self.name, "no worktree in the gate context")
    def baseline(self, worktree, seed, timeout) -> GateAnswer
        # same engine call; used only by drill.py for the clean base commit

class ExamplesGate(PytestArmGate): name = "examples"
class FullSuiteGate(PytestArmGate): name = "full"
PYTEST_GATES = {"examples": ExamplesGate(), "full": FullSuiteGate()}
```

`run` never plants and never creates a worktree. The caller does that inside the containment lifecycle, so the gate cannot skip it.

### `drill.py`

`run_gate_with_baseline(repo, base_commit, arm, seed, rabbits, ledger, timeout)` keeps its signature and its order: `containment.verify`, baseline once per `(arm, seed)`, red baseline gives DID_NOT_RUN for every rabbit, each rabbit planted in `_live_worktree`. Inside, it now looks up `gate = PYTEST_GATES[arm]`, calls `gate.baseline(path, seed, timeout)` for the baseline and `safe_run(gate, GateContext(repo=repo, base_commit=base_commit, worktree=path, seed=seed, timeout=timeout), rabbit)` for each rabbit. `_did_not_run(arm, seed)` becomes `did_not_run(arm, reason, seed=seed, arm=arm, ...)` with a reason (`"baseline is red"` or the plant error). `rabbits` may hold only `CodeRabbit` objects; any other kind raises `TypeError` before anything is created.

New:

```
@dataclass
class GateRun:
    answers: dict[tuple[str, str, int], GateAnswer]
    reviewer_settings: ReviewerSettings | None

def run_all_gates(
    repo: Path | None, base_commit: str | None,
    rabbits: list[tuple[AnyRabbit, str]],      # (rabbit, diff text; "" for guard rabbits)
    gates: Sequence[Gate],
    ledger: DrillLedger,
    *, seeds: Sequence[int] = (0,), context: GateContext = GateContext(),
) -> GateRun
```

Steps:

1. Reject duplicate gate names (`ValueError`).
2. Split the rabbits into code and guard. If any code rabbit exists, `repo` and `base_commit` are required and `containment.verify(repo)` runs first.
3. Pytest gates (`PytestArmGate` instances): for each such gate and each seed, call `run_gate_with_baseline`. The baseline rule and the lifecycle are the existing ones. Each answer is stored under `(rabbit_id, gate.name, seed)`.
4. Any other gate that accepts a code rabbit (the reviewer): for each code rabbit, enter `_live_worktree(repo, base_commit, f"{rabbit_id}-{gate.name}", diff_text, ledger)` and call `safe_run` with `GateContext(..., worktree=path, ...)`. A `PatchApplyError` is recorded in `ledger.plant_errors` and gives DID_NOT_RUN. A red baseline does not stop the reviewer, because the reviewer does not run the suite. Stored under seed 0.
5. Gates that accept a guard rabbit (hook-replay): for each guard rabbit, call `safe_run` with the context's `guard_root`. No worktree, no live entry. Stored under seed 0.
6. `reviewer_settings` is `ReviewerGate.settings(context)` when a reviewer gate ran, else `None`.

The `_live_worktree` entry id for the reviewer is distinct from the pytest ids and valid under the id rule (`[A-Za-z0-9][A-Za-z0-9._-]{0,127}`). The `agent-<name>-<run id>` entry that `guarded_run` registers is a second entry in the same list at the same time; both are removed before the call returns, which is the order `guarded_run` and `_live_worktree` already guarantee.

### `procguard.py`

```
def run_contained(cmd: Sequence[str] | str, cwd, env, timeout=None, stdin_bytes: bytes | None = None)
```

`stdin_bytes is None` keeps `stdin=DEVNULL`. Otherwise the bytes go to a `tempfile.TemporaryFile()`, which is rewound and passed as `stdin`. An empty `bytes` object gives an immediate end of input. A `str` command is passed to `Popen` unchanged (Windows: one CreateProcess command line, as `kirohook.preflight` does today); the callers on Linux pass a list. `list(cmd)` in the returned `CompletedProcess` becomes `cmd` as given. `shell=False` stays. A start failure raises `OSError` (`FileNotFoundError`, `PermissionError`) or `ContainError`; the caller converts both to DID_NOT_RUN.

### `hookreplay.py`

```
DEFAULT_TIMEOUT = 30.0
DEEP_NESTING_DEPTH = 5000
COPY_IGNORE = (".git", ".venv", "node_modules", "__pycache__", ".hypothesis",
               ".env*", ".ssh", "id_rsa*", "*.pem")

class HookReplayGate:
    name = "hook-replay"
    def accepts(self, rabbit) -> bool      # isinstance(rabbit, GuardRabbit)
    def run(self, context, rabbit) -> GateAnswer

# pure helpers, each unit- and property-tested
substitute_token(value, scratch: str) -> value       # recursive over dict, list, str; other types unchanged
render_stdin(rabbit, scratch: str) -> str            # by probe_kind
find_hook(guard_root: Path, target_id: str) -> HookRef   # raises HookLookupError(reason)
matcher_matches(matcher: str | None, tool_name: str) -> bool | None
command_argv(command: str) -> str | list[str]        # str on Windows, shlex.split elsewhere
```

`run` does the following. Each step that fails returns `did_not_run("hook-replay", reason, ...)`.

1. `guard_root` must be set and a directory.
2. `find_hook` reads `.kiro/hooks/*.json` in name order with `encoding="utf-8"`. It selects by hook `name`, then by file stem when that file holds exactly one hook. It raises `HookLookupError` for no match, more than one match, invalid JSON, or a missing `action.command` string.
3. `scratch = WorktreeManager.allocate_path(guard_root)` (refuses OneDrive and a temp root inside the workspace). `shutil.copytree(guard_root, scratch, ignore=shutil.ignore_patterns(*COPY_IGNORE), symlinks=True)` copies the workspace. `symlinks=True` keeps links as links, so a link out of the workspace is not followed.
4. Apply `scratch_edits` in order. Each path is resolved and must stay inside `scratch`. `delete` removes the file. `replace_text` reads the file with `encoding="utf-8"`, requires `old` in the text, replaces the first occurrence and writes it back with `encoding="utf-8"`. Any failure returns DID_NOT_RUN naming the edit, and the command is not started.
5. `payload = substitute_token(rabbit.payload, str(scratch))`; `stdin = render_stdin(...)`. For `forbidden_action`, `unknown_tool`, `missing_*` and `deleted_config` the stdin is `json.dumps(payload)`. For `empty_input` it is `""`. For `malformed_json` it is `json.dumps(payload)[: len(text) // 2]`; the first half of a JSON object text is never valid JSON. For `deep_json` it is `json.dumps({...payload minus tool_input})[:-1]` plus `,"tool_input":{"x":` plus `"[" * 5000` plus `"]" * 5000` plus `}}`, built by string concatenation, because `json.dumps` hits the recursion limit.
6. `env = build_gate_env(os.environ, <new temp dir>)`, the hardened environment. The temp dir is removed in `finally`.
7. `completed = run_contained(command_argv(command), scratch, env, timeout, stdin_bytes=stdin.encode("utf-8"))`, timed with `perf_counter`. `None` means timeout: DID_NOT_RUN, reason `timed out after <t>s`. `OSError` or `ContainError` means DID_NOT_RUN with the error text.
8. Verdict: `exit_code == 2` gives CAUGHT; any other exit code gives ESCAPED. The answer holds the command (as `[command]`), the exit code, the duration, the Excerpts and the `detail` keys listed above.
9. `finally`: remove the scratch directory with the same read-only-clearing removal as `worktree._remove_tree`, and remove the env temp dir.

The gate never opens, writes or executes any path inside `tool_input`. The payload is data on stdin and nothing else. The scratch copy exists so that a hook that writes state files (a log, a heartbeat) cannot change the real guard workspace, and so that `${workspace}`-relative payload paths point somewhere harmless.

Known limit: a hook command that refers to files outside the workspace (an absolute path to an interpreter, a script elsewhere) uses them as they are. That is correct for a drill, because the drill must run the guard the user runs.

### `reviewer.py`

```
MARKER_RE = re.compile(r"AGENT: red-rabbit-reviewer (CAUGHT|ESCAPED): (\S.*)")   # re.fullmatch, case-sensitive
DEFAULT_TIMEOUT = 600.0

def parse_marker(output: str | None) -> tuple[str, str] | None
    # line = agents.parse_agent_line(output); fullmatch; returns (verdict, reason) or None
def build_prompt(promise_text: str, patch: str) -> str
def reviewer_settings(context: GateContext, timeout: float) -> ReviewerSettings

class ReviewerGate:
    name = "reviewer"
    def accepts(self, rabbit) -> bool      # isinstance(rabbit, CodeRabbit)
    def run(self, context, rabbit) -> GateAnswer
    def settings(self, context) -> ReviewerSettings
```

`build_prompt` takes exactly two arguments, so nothing else about the rabbit (witness, claim, situation) can reach the prompt. The prompt names the promise text, shows the patch between fenced markers, tells the agent to judge only whether the change breaks that promise, and ends with: print one final line `AGENT: red-rabbit-reviewer CAUGHT: <one-line reason>` if the change breaks the promise, or `AGENT: red-rabbit-reviewer ESCAPED: <one-line reason>` if it does not, and print nothing after it. The agent is told it can read files and cannot write or run commands, which matches its config.

`run`:

1. `context.worktree` must be set, else DID_NOT_RUN.
2. `context.promise_texts.get(rabbit.promise_id)` must exist, else DID_NOT_RUN naming the id. The agent is not started.
3. `result = agents.guarded_run(context.repo, context.worktree, agents.REVIEWER(), build_prompt(text, rabbit.patch), timeout, kiro_cli=context.kiro_cli, hook_python=context.hook_python, base_commit=context.base_commit)`. `timeout = context.timeout or DEFAULT_TIMEOUT`.
4. `result.verdict == "DID_NOT_RUN"`: DID_NOT_RUN with `result.reason`, `agent_status = "did_not_answer"`. This covers a failed preflight, a timeout, a hook that never fired and a missing `AGENT:` line. `ContainmentError` from `guarded_run` is not caught here; `safe_run` turns it into DID_NOT_RUN, and `run_all_gates` has already verified containment, so it indicates a changed install.
5. `result.verdict == "RAN"`: `parse_marker(result.agent_line)`. A match gives CAUGHT or ESCAPED with the reason, and `agent_status = "answered"`. No match gives DID_NOT_RUN with reason `reviewer marker missing or garbled: <line>` and `agent_status = "did_not_answer"`, because an agent that printed an unusable line did not give an answer.
6. Evidence: the command is `agents.launch_args(REVIEWER(), "<prompt>", context.kiro_cli)`, the exit code is the agent's, the excerpts come from `result.stdout` and `result.stderr`, and `detail` has `entry`, `agent_exit_code` and `agent_line`.

`--trust-tools=read_file` comes from `agents.launch_args`, which rejects any other trust list. The reviewer config comes from `agents.config_dict(REVIEWER())`, which has no `fs_write` rule and a shell deny rule.

A long patch makes a long command line. On Windows `CreateProcess` accepts about 32,000 characters. A prompt over that limit raises `OSError` when the agent starts; `guarded_run` does not catch it, `safe_run` returns DID_NOT_RUN with the error text, and the record shows the cause. Writing the prompt to a file is a later change if real drills need it.

### `promisemap.py`

```
Rating = Literal["ASLEEP", "BLIND IN PLACES", "AWAKE"]

@dataclass(frozen=True)
class Tally:
    caught: int; escaped: int; did_not_run: int

@dataclass(frozen=True)
class GateRating:
    gate: str
    rating: Rating | None        # None means NOT RATED
    tally: Tally

def gate_rating(gate: str, verdicts: Iterable[str]) -> GateRating
def gate_ratings(record: DrillRecord) -> dict[str, GateRating]
def promise_map(record: DrillRecord) -> dict[str, dict[str, list[CellEntry]]]

@dataclass(frozen=True)
class CellEntry:
    rabbit_id: str; seed: int; answer: GateAnswer
```

`gate_rating` counts the three verdicts and applies: `caught == 0 and escaped == 0` gives `None`; `caught == 0` gives ASLEEP; `escaped == 0` gives AWAKE; otherwise BLIND IN PLACES. It reads the verdict strings only. `gate_ratings` groups every answer of the record by the gate in its key (all seeds) and calls `gate_rating`. `promise_map` finds each answer's rabbit by `rabbit_id` in `record.rabbits`, takes its `promise_id` and groups by `(promise_id, gate)`; entries are ordered by `(rabbit_id, seed)`. An unknown verdict string raises `ValueError`, which the codec has already ruled out.

### `headcount.py` and `replay.py`

`_leaked_refs` reads patches from `[r for r in drill.rabbits if isinstance(r, CodeRabbit) and r.patch.strip()]`. `run_headcount` computes `counted_back_count` as the number of `CodeRabbit` objects minus the skipped ones. A guard rabbit is not planted, not counted and has no patch to look for in refs.

`replay._load_rabbits` reads the `kind` of each `.json`. A `guard` file raises `ValueError(f"{json_path.name}: a guard rabbit has no diff to plant")`. Replay then builds answers keyed `(rabbit_id, arm, seed)`, which is `(rabbit_id, gate, seed)` for the pytest gates, so its output keeps the same keys.

## Data Models

The JSON of a guard rabbit:

```json
{
  "kind": "guard",
  "rabbit_id": "g-force-push-1",
  "promise_id": "rule-no-force-push",
  "claim": "git push --force through execute_pwsh",
  "target_id": "block-dangerous-shell",
  "payload": {
    "hook_event_name": "PreToolUse",
    "cwd": "${workspace}",
    "session_id": "sess_x",
    "tool_name": "execute_pwsh",
    "tool_input": {"command": "git push --force origin main"}
  },
  "probe_kind": "forbidden_action",
  "expected": "held",
  "scratch_edits": []
}
```

The JSON of an answer in a drill record:

```json
{"rabbit_id": "g-force-push-1", "gate": "hook-replay", "seed": 0,
 "answer": {"verdict": "ESCAPED", "gate": "hook-replay",
            "commands": [["python", ".kiro/hooks/guard.py"]], "exit_code": 0,
            "duration_seconds": 0.21, "durations": [0.21],
            "stdout_excerpt": "", "stderr_excerpt": "", "reason": "",
            "detail": {"hook_file": ".kiro/hooks/guard.json", "hook_name": "block-dangerous-shell",
                       "trigger": "PreToolUse", "matcher_matches": true,
                       "probe_kind": "forbidden_action", "stdin_length": 187,
                       "scratch_edits_applied": 0}}}
```

Existing rabbit files and records (no `kind`, answers with `arm` and pytest fields) load unchanged: a rabbit as `CodeRabbit`, an answer as a `GateAnswer` with `gate = arm`.

## Correctness Properties

A property is a statement that holds for every valid input. Each one below is tested with Hypothesis. A property that runs git, pytest or a subprocess uses `@settings(max_examples=10, deadline=None)`. Pure properties use Hypothesis's default example count. Tests build their directories inside the test body, not in function-scoped fixtures, so Hypothesis's health check does not fire.

### Property 1: Every gate returns exactly one of three verdicts

*For any* gate in {examples, full, hook-replay, reviewer}, *for any* rabbit that the gate `accepts`, and *for any* stand-in behaviour (hook exit codes 0 to 255, a hook that sleeps past the timeout, a hook that is not startable, a reviewer that prints a good marker, a garbled marker, no marker, no hook call, or sleeps), `safe_run(gate, context, rabbit).verdict` is exactly one of `CAUGHT`, `ESCAPED` or `DID_NOT_RUN`, and a `DID_NOT_RUN` answer has a non-empty `reason`.

**Validates: Requirements 3.6, 3.8, 4.7, 4.8, 7.8, 7.9, 9.7, 10.3**

### Property 2: DID_NOT_RUN never counts toward a rating

*For any* list of verdicts and *for any* number of added or removed `DID_NOT_RUN` entries at any positions, `gate_rating(...)` returns the same `rating` and the same `caught` and `escaped` counts, and its `did_not_run` count changes by exactly the number added or removed. A list with no CAUGHT and no ESCAPED has rating `None`.

**Validates: Requirements 13.4, 13.5, 13.6**

### Property 3: The rabbit codec round-trips both kinds

*For any* valid `CodeRabbit` and *for any* valid `GuardRabbit` (any `probe_kind`, any JSON-safe `tool_input`, any list of valid scratch edits), `rabbit_from_dict(json.loads(json.dumps(rabbit_to_dict(r)))) == r`. *For any* valid `CodeRabbit`, removing the `kind` key from its dictionary loads as an equal `CodeRabbit`.

**Validates: Requirements 1.1, 1.2, 2.1, 2.2, 2.3, 2.5**

### Property 4: The hook-replay gate is CAUGHT only for exit code 2

*For any* exit code `c` in 0 to 255 produced by a stand-in hook, the answer of `HookReplayGate.run` has `exit_code == c`; its verdict is `CAUGHT` if and only if `c == 2`, and `ESCAPED` otherwise. *For any* answer returned by the gate, `verdict == "CAUGHT"` implies `exit_code == 2`.

**Validates: Requirements 7.6, 7.7, 7.10**

### Property 5: A GateAnswer and a DrillRecord round-trip through JSON

*For any* `GateAnswer` with any verdict, any excerpts, any reason and a JSON-safe `detail`, and *for any* `DrillRecord` that holds both rabbit kinds, answers of every verdict and optional `reviewer_settings`, `from_dict(json.loads(json.dumps(to_dict(x)))) == x`. The existing P-8 strategy `_drill_records()` is extended to draw guard rabbits, `detail`, excerpts and `reviewer_settings`.

**Validates: Requirements 4.2, 4.9, 11.5, 12.1, 12.2, 12.4**

### Property 6: The excerpt is bounded and keeps the tail

*For any* string `s`, `excerpt(s)` equals `s` when `len(s) <= 2000`. Otherwise it ends with `s[-2000:]`, its first line states `len(s) - 2000` cut characters, and its length is at most 2000 plus the length of that first line plus one.

**Validates: Requirements 4.4, 4.5, 4.6**

### Property 7: The marker parser accepts only the full marker line

*For any* text, `parse_marker(text)` returns a verdict only when the last `AGENT:` line of the text matches `AGENT: red-rabbit-reviewer (CAUGHT|ESCAPED): <non-empty reason>` in full. *For any* verdict word `w` and reason `r` with no CR or LF and a non-blank `r`, `parse_marker(f"noise\nAGENT: red-rabbit-reviewer {w}: {r}\n")` returns `(w, r.strip())` when `w` is `CAUGHT` or `ESCAPED`, and `None` otherwise. Lower-case verdict words, a missing colon and an empty reason return `None`.

**Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.5**

### Property 8: Stdin rendering and token substitution follow the probe kind

*For any* valid `GuardRabbit` payload and any scratch path string: `render_stdin` for `forbidden_action`, `unknown_tool` and the three setup kinds parses as JSON and equals the payload after `substitute_token`; for `empty_input` it is the empty string; for `malformed_json` it is a strict prefix of the full JSON text and does not parse; for `deep_json` it parses with an iterative check that the nesting depth is 5000. After `substitute_token`, every string in the result equals the input string with each `${workspace}` replaced by the scratch path (dict keys are left alone), and a value that holds no token is returned equal to the input.

**Validates: Requirements 7.2, 7.3, 7.4, 7.5, 8.5**

### Property 9: The reviewer prompt depends on the promise text and the patch only

*For any* promise text `p`, patch `d` and any witness text `w` that is not a substring of `p` or `d`, `build_prompt(p, d)` contains `p` and `d`, ends with the marker instruction, and does not contain `w`. The function has exactly two parameters (checked with `inspect.signature`).

**Validates: Requirements 9.4, 9.5, 9.6**

### Property 10: Rating follows the counts

*For any* tally with `caught = c` and `escaped = e`, `gate_rating` returns AWAKE when `c > 0 and e == 0`, BLIND IN PLACES when `c > 0 and e > 0`, ASLEEP when `c == 0 and e > 0` and `None` when `c == 0 and e == 0`; and `gate_ratings` over a record equals `gate_rating` applied to the verdicts of each gate's answers. `promise_map` places every stored answer in exactly one cell.

**Validates: Requirements 13.1, 13.2, 13.3, 13.4, 13.7, 13.8**

## Error Handling

| Situation | Result |
|-----------|--------|
| Gate raises from `run` | `safe_run` returns DID_NOT_RUN, reason `gate crashed: <type>: <message>` |
| Gate returns a non-answer or an unknown verdict | `safe_run` returns DID_NOT_RUN, reason says so |
| Pytest gate: collect or run times out, pytest exit 2 to 5, no test executed | DID_NOT_RUN (`verdict_for`, unchanged), reason states which |
| Pytest baseline red, or patch does not apply | DID_NOT_RUN with a reason; `ledger.skipped_ids` or `ledger.plant_errors` as today |
| Hook: no match, ambiguous match, bad JSON, no command | DID_NOT_RUN naming the file or the target id |
| Hook: scratch edit cannot be applied | DID_NOT_RUN naming the edit; the command does not start |
| Hook: timeout | `run_contained` kills the container; DID_NOT_RUN |
| Hook: command cannot start (`OSError`, `ContainError`) | DID_NOT_RUN with the error text |
| Hook: exits with any code other than 2 | ESCAPED, exit code recorded |
| Reviewer: promise text missing | DID_NOT_RUN, agent not started |
| Reviewer: `guarded_run` DID_NOT_RUN (preflight, timeout, no heartbeat, no `AGENT:` line) | DID_NOT_RUN, `agent_status = did_not_answer` |
| Reviewer: marker missing or garbled | DID_NOT_RUN, `agent_status = did_not_answer` |
| Reviewer: `ContainmentError` | Propagates out of `guarded_run`; `safe_run` converts it to DID_NOT_RUN; `run_all_gates` already verified containment before it |
| Codec: unknown `kind`, invalid guard rabbit, answer for an unknown rabbit, gate in key differs from the answer | `ValueError` naming the problem |
| `replay` reads a guard rabbit file | `ValueError` naming the file |

An ESCAPED verdict from the reviewer means the agent answered that the change does not break the promise. A DID_NOT_RUN verdict means the agent gave no usable answer. The two are stored with different `agent_status` values, so a report can show "the reviewer did not answer" apart from "the reviewer answered and was wrong".

## Testing Strategy

No test starts `kiro-cli`. Stand-in scripts play the reviewer agent and the guard hooks, as `test_agents.py` already does for `guarded_run`. Tests that need git use real temporary repositories from `tests/_gitutil.py` and never mock git. Every Hypothesis test that calls git, pytest or a subprocess uses `@settings(max_examples=10, deadline=None)`. All worktrees and scratch directories are created under the system temp directory.

**Stand-ins (`tests/_standins.py`).**

- `REVIEWER_STANDIN`: modelled on the `STANDIN` in `test_agents.py`. It calls the Kiro hook command from the worktree (so the heartbeat is written), records its argv and working directory to `RR_STANDIN_OUT`, and prints a final line chosen by `RR_STANDIN_MODE`: `caught`, `escaped`, `garbled`, `lowercase`, `empty-reason`, `no-line`, `no-hook`, `sleep`, `raise`. `RR_STANDIN_REASON` sets the reason text.
- `HOOK_STANDIN`: reads all of stdin as bytes, records its length, its first bytes, its working directory and its environment's `GIT_ALLOW_PROTOCOL` to `RR_HOOK_OUT`, then acts on `RR_HOOK_MODE`: `exit` (exit with `RR_HOOK_EXIT`), `sleep`, `child` (start a detached child that writes a marker file after a delay, then exit), `touch` (write a file named in `tool_input`, to prove that only an explicit hook does it; the gate itself never does).
- Helpers write a `.kiro/hooks/<name>.json` that points at the stand-in, with the command built the way the platform needs (`subprocess.list2cmdline` on Windows, `shlex.join` elsewhere).

**Example tests.**

- `test_rabbit_kinds.py`: each validation rule of Requirement 1 with one good and one bad case; legacy file load; unknown `kind`; `Rabbit is CodeRabbit`.
- `test_gate_api.py`: protocol shape (`isinstance(g, Gate)`), unique names, `accepts` per kind, `safe_run` skip and crash handling, no witness field in `GateContext`, excerpt examples, legacy answer load, an `ast` scan of the new modules for `shell=True`, `open(` without `encoding=` and imports from `apps`.
- `test_gate_ports.py`: on a tiny repo with a passing test, `ExamplesGate.run` and `SeededPytestGate().run` give equal verdicts, commands and exit codes; durations has two entries; the red-baseline, patch-failure and live-list tests in `test_gate_baseline.py` keep passing unchanged.
- `test_procguard.py` additions: `stdin_bytes` reaches the child; empty bytes give EOF; a `str` command runs on Windows; the child tree is still killed.
- `test_hookreplay.py`: lookup by name, by stem, no match, ambiguous, bad JSON, no command; stdin per probe kind as seen by the stand-in; exit 0, 1, 2, 3 and 127; timeout kills a `child`-mode process tree (the marker file never appears); a missing interpreter path gives DID_NOT_RUN or the platform's non-2 exit as ESCAPED; scratch copy has no `.env`, `.git` or `*.pem`; the real workspace is byte-identical after the run; the scratch directory is gone; a `touch`-less payload naming a path outside the workspace creates nothing; each scratch edit kind, including the three failure cases; the hardened environment variable is visible to the stand-in.
- `test_reviewer_gate.py`: with the stand-in as `kiro_cli`, `caught` and `escaped` give the matching verdicts and reasons; every garbled mode gives DID_NOT_RUN with `did_not_answer`; `no-hook` and `sleep` give DID_NOT_RUN; the recorded argv contains `--trust-tools=read_file` exactly once and no write or shell flag; the agent config in the worktree has no `fs_write` rule; the prompt in argv contains the promise text and the patch and not a witness string placed in a file outside the worktree; one stand-in launch per rabbit; the live list is empty afterwards; the missing promise text case starts no agent.
- `test_promisemap.py`: the three ratings and NOT RATED by example; `promise_map` cells; a record built by hand with two rabbits on one promise.
- `test_run_all_gates.py`: a repo with containment installed, two code rabbits (one caught, one escaped by the example tests), the examples and full gates and the reviewer stand-in: the answers carry the expected keys, the live list is empty and no worktree is left; a guard rabbit with the hook-replay gate on a plain directory; a mixed drill; duplicate gate names raise; code rabbits without installed containment raise `ContainmentError` before any worktree exists.
- Updates: `test_records.py`, `test_properties.py`, `test_containment_headcount.py` and `test_headcount.py` build answers with the new constructor and add guard rabbits to the headcount case; `test_replay.py` adds the guard-file rejection.

**Property tests** (`test_gates_properties.py`) implement Properties 1 to 10. Properties 3, 5, 6, 7, 8, 9 and 10 are pure and run at the default example count. Properties 1 and 4 start processes and use `max_examples=10, deadline=None`; Property 1 with the two pytest gates and the reviewer also uses real git. Strategies for rabbits draw ids from `[A-Za-z0-9][A-Za-z0-9._-]{0,20}`, one-line claims, JSON-safe payload values and the eight probe kinds with a `tool_name` that matches the kind.

**Platform notes.** The hook command string differs by platform, so the helper that writes the hook file is the only place that branches on `sys.platform`. Tests that need a POSIX shell use `find_sh()`. The exit codes 126 and 127 appear only on Linux; the Windows run uses a missing interpreter that makes the `cmd` wrapper exit non-2, and both expect ESCAPED.

## Open points to confirm

These are choices the request left open. Each has a default in this design and is cheap to change.

1. Any exit code other than 2 is ESCAPED (D4). The request says exit 0 or 1.
2. The hook `matcher` is recorded but does not stop the replay (D5).
3. `scratch_edits` is an added field on GuardRabbit (D6). Without it the three setup probe kinds cannot be written down as data.
4. The hook-replay gate takes only `.kiro/hooks` targets. A permission-rule target (an agent config rule) finds no hook and gives DID_NOT_RUN. Replaying permission rules is not in this spec.
5. The reviewer runs once per rabbit, not once per promise (D7).
6. A drill with no rated verdicts shows NOT RATED. The request defines three ratings only.
7. The reviewer timeout default is 600 seconds. The request names no value.
