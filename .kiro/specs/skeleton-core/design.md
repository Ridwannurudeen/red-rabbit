# Design: skeleton-core

## Overview

The `redrabbit` package lives entirely in `skeleton/redrabbit/`. It has no runtime dependencies beyond the Python 3.12 standard library. All seven primitives described in `requirements.md` are implemented as separate modules within that package, with a thin public API re-exported from `redrabbit/__init__.py`.

No module in `skeleton/` imports from `apps/`. The dependency arrow runs upward only.

---

## Module map

```
skeleton/
  redrabbit/
    __init__.py          # re-exports the public surface
    parser.py            # Promise parser
    records.py           # Promise, Rabbit, GateAnswer, DrillRecord dataclasses + JSON codec
    worktree.py          # WorktreeManager
    gate.py              # SeededPytestGate
    headcount.py         # run_headcount()
    drill.py             # run_gate_with_baseline(): baseline owner, used by replay
    replay.py            # replay() entry point + CLI shim (main)
    __main__.py          # CLI entry point for `python -m redrabbit replay ...`; calls replay.main()
  tests/
    fixtures/
      requirements/
        sample-a.md
        sample-b.md
    test_parser.py
    test_records.py
    test_worktree.py
    test_gate.py
    test_headcount.py
    test_replay.py
    test_properties.py   # all Hypothesis suites
```

---

## Data structures

### `Promise`

```
Promise(
    id: str,            # label from source, e.g. "AC-3" or "3"
    text: str,          # all lines of the criterion, verbatim
    source_line: int,   # 1-based line number where the criterion begins
)
```

### `ParseWarning`

```
ParseWarning(
    message: str,       # human-readable description
    lines: list[int],   # 1-based line numbers of the offending content
)
```

### `ParseResult`

```
ParseResult(
    promises: list[Promise],
    warnings: list[ParseWarning],
)
```

### `Rabbit`

```
Rabbit(
    rabbit_id: str,      # unique per rabbit; two rabbits may share promise_id
    promise_id: str,
    patch: str,          # unified diff, as a string
    patch_id: str,       # first field of "git patch-id --stable" output
    claim: str,          # single-line planter description
    situation: str,      # code situation the patch targets
    status: Literal["planted", "witnessed", "failed"],
)
```

`patch_id` is computed by piping the unified diff text into `git patch-id --stable` and taking the first whitespace-separated field of the output line.

### `GateAnswer`

```
GateAnswer(
    verdict: Literal["CAUGHT", "ESCAPED", "DID_NOT_RUN"],
    commands: list[list[str]],   # collect command first, then run command
    exit_code: int | None,       # None on timeout
    seed: int,
    arm: Literal["examples", "full"],
    duration_seconds: float,
    tests_selected: int,         # from --collect-only pass
    tests_executed: int,         # JUnit testcases that passed, failed or errored (skipped excluded)
    failing_test_ids: list[str], # from JUnit XML
    warnings: list[SeedWarning],
)
```

### `SeedWarning`

```
SeedWarning(
    test_id: str,        # pytest node id of the offending test
    reason: str,         # "explicit seed", "derandomize", or "settings profile"
)
```

### `DrillRecord`

```
DrillRecord(
    base_commit: str,                        # full 40-character SHA
    spec_file: str,                          # path as a string
    spec_hash: str,                          # hex SHA-256
    rabbits: list[Rabbit],
    answers: dict[tuple[str, str, int], GateAnswer],
                                             # key: (rabbit_id, arm, seed)
    baseline_answers: dict[tuple[str, int], GateAnswer],
                                             # key: (arm, seed)
    worktree_paths: list[str],               # every worktree created during this drill
    planted_count: int,                      # engine counter; incremented per mutant worktree
    started_at: str,                         # ISO-8601
    ended_at: str,                           # ISO-8601
    commands: list[list[str]],               # every subprocess command list issued
    python_version: str,
    pytest_version: str,
    hypothesis_version: str,
    git_version: str,
    reviewer_answers_present: bool,          # always False for replay records
)
```

---

## Module responsibilities

### `parser.py`

The parser is a single-pass line reader. It scans for the first level-2 heading that matches `## Acceptance Criteria` (case-insensitive) and then reads lines until it hits the next level-2 heading or end of file.

A numbered criterion is recognised by this pattern at the start of a non-blank line:

```
<digit(s)>. optionally followed by [<label>] or **[<label>]**
```

If a bracket label is present, it becomes the promise id. Otherwise the digit string is the id.

Only lines that begin with at least one whitespace character are treated as continuations of the current criterion. An unindented non-header line inside the Acceptance Criteria section triggers a `ParseWarning`; it is never silently discarded.

A missing Acceptance Criteria section is reported as a `ParseWarning` with an appropriate message; it does not silently return an empty result. A present-but-empty section returns zero promises and zero warnings.

### `records.py`

Provides `dataclass` definitions for all data structures above, plus the following functions:

- `rabbit_to_dict(r: Rabbit) -> dict` — converts a `Rabbit` to a plain JSON-serialisable dict.
- `rabbit_from_dict(d: dict) -> Rabbit` — inverse of the above.
- `drill_record_to_dict(dr: DrillRecord) -> dict` — full serialiser; the `answers` key becomes a list of `{"rabbit_id", "arm", "seed", "answer": {...}}` objects so JSON does not require tuple keys; `baseline_answers` becomes a list of `{"arm", "seed", "answer": {...}}` objects.
- `drill_record_from_dict(d: dict) -> DrillRecord` — inverse.

All serialisers validate required keys and raise `ValueError` on missing or malformed data.

### `worktree.py`

`WorktreeManager` is a context manager and also supports explicit `create()` / `remove()` calls.

**`create(repo: Path, commit: str, patch: str | None) -> Path`**

1. Resolves `tempfile.gettempdir()` and raises `WorktreeError` if any path component matches `"OneDrive"` (case-insensitive on Windows, case-sensitive on Linux). Nothing is created on disk when this check fails.
2. Calls `git worktree add --detach <tempdir> <commit>` where `<tempdir>` is a fresh directory obtained from `tempfile.mkdtemp()`.
3. If `patch` is supplied, encodes it as `patch.encode("utf-8")` and pipes the resulting bytes into `git apply` via `stdin=subprocess.PIPE` with `text=False` (binary mode), running inside the new worktree directory. The repository is configured with `core.autocrlf=false` for this operation.
   When the patch text comes from a `.diff` file, that file was read with `encoding="utf-8"` and `newline=""`, so `\r\n` line endings reach `git apply` unchanged.
4. Returns the worktree `Path`.

**`remove(path: Path) -> None`**

1. If `path` does not exist on disk, runs `git worktree prune` and returns.
2. Otherwise runs `git worktree remove --force <path>`, then `git worktree prune`.
3. If the directory still exists after step 2, removes it with `shutil.rmtree`.

All `subprocess.run` calls use argument lists, `shell=False`, and `encoding="utf-8", errors="replace"`. All `open()` calls pass `encoding="utf-8"`. Patch data is passed as bytes (step 3 above uses `text=False`).

### `gate.py`

`SeededPytestGate.run(worktree: Path, arm: str, seed: int, timeout: float | None) -> GateAnswer`

1. Builds the arm flags: `["-m", "not hypothesis"]` for `"examples"`, `[]` for `"full"`.
2. Runs a preliminary `--collect-only -q` pass: `[sys.executable, "-m", "pytest", "--collect-only", "-q", "--hypothesis-seed=<seed>"] + arm_flags + [str(worktree)]`. Records the selected test ids from stdout. This command is appended to `GateAnswer.commands`.
3. Runs the full test command: `[sys.executable, "-m", "pytest", "--hypothesis-seed=<seed>", "--junitxml=<tmp>"] + arm_flags + [str(worktree)]`. This command is also appended to `GateAnswer.commands`. Both commands are run with `cwd` set to the worktree root and with the worktree's package root prepended to `PYTHONPATH`, so that imports resolve to the mutated copy rather than any installed original. The package root is the first ancestor of the worktree that contains a `pyproject.toml` or `setup.py`.
4. Reads the JUnit XML from `<tmp>` to extract executed test ids and failing test ids. A `<testcase>` is executed when it passed, failed or errored; a `<testcase>` with a `<skipped>` child is not executed. `tests_executed` is the count of executed testcases, so a suite where every testcase is skipped has `tests_executed == 0`.
5. Determines the verdict using this exact mapping:
   - Exit code 2 (collection error), 3 (internal crash), 4 (usage error), or 5 (no tests collected) → `DID_NOT_RUN`
   - Timeout → `DID_NOT_RUN`
   - Zero tests executed (skipped and deselected testcases do not count, so an all-skipped suite is zero executed) → `DID_NOT_RUN`
   - Exit code 1 with at least one test executed → `CAUGHT`
   - Exit code 0 with at least one test executed → `ESCAPED`
6. Scans each collected test file for `@seed(`, `derandomize=True`, and for settings profiles registered or loaded in `conftest.py` via source inspection, appending `SeedWarning` entries.

### `drill.py`

The baseline owner. The gate never runs a baseline itself.

```
@dataclass
class DrillLedger:
    baseline_answers: dict[tuple[str, int], GateAnswer]   # the baseline cache
    worktree_paths: list[str]                              # every worktree created
    planted_count: int                                     # incremented per mutant worktree
    commands: list[list[str]]

def run_gate_with_baseline(
    repo: Path,
    base_commit: str,                 # full 40-character SHA
    arm: Literal["examples", "full"],
    seed: int,
    rabbits: list[tuple[Rabbit, str]],  # (rabbit, diff text read with newline="")
    ledger: DrillLedger,
    timeout: float | None = None,
) -> dict[str, GateAnswer]            # key: rabbit_id
```

Behaviour:

1. If `(arm, seed)` is not in `ledger.baseline_answers`, create a clean worktree from `base_commit` (no patch), run `SeededPytestGate.run` once, store the answer in `ledger.baseline_answers`, and remove the baseline worktree in a `finally` block. A cached pair is never run again.
2. If the baseline is not green (exit code non-zero, or zero tests executed), return `DID_NOT_RUN` for every rabbit without creating any mutant worktree.
3. Otherwise, for each rabbit: create a worktree with the patch, increment `ledger.planted_count`, run the gate, and remove the worktree in a `finally` block.
4. Every worktree path created is appended to `ledger.worktree_paths`.

Every test or text that refers to the baseline check calls `run_gate_with_baseline`.
### `headcount.py`

```
@dataclass(frozen=True)
class HeadcountReport:
    planted_count: int                      # drill.planted_count
    counted_back_count: int                 # len(drill.rabbits) re-read from the drill record on disk
    leftover_worktrees: list[str]           # worktree_paths still registered or on disk
    rabbit_refs: list[tuple[str, str]]      # (ref name, rabbit_id) for every ref that reaches a rabbit

run_headcount(repo: Path, drill: DrillRecord) -> HeadcountReport
```

`drill` is a `DrillRecord` the caller has just re-read from the drill record JSON on disk. `run_headcount` returns a `HeadcountReport` when all checks pass (`leftover_worktrees` and `rabbit_refs` empty, the two counts equal). It raises `HeadcountError` (a subclass of `RuntimeError`) with a descriptive message on any mismatch, after building the report so the message can include its contents.

1. **Stale worktrees.** Runs `git worktree list --porcelain`. A path in `drill.worktree_paths` is leftover if `Path(p).resolve()` is in the set of resolved registered paths OR `Path(p).resolve().exists()`. Both sides use `Path.resolve()`. This catches a path registered but missing on disk and a path on disk but not registered. A path neither registered nor on disk is fine.

2. **Leaked rabbit tree.** Collects start commits and walks every commit reachable from them with `git rev-list`:
   - `HEAD`, resolved explicitly with `git rev-parse HEAD`, so a detached HEAD is covered;
   - every branch (`refs/heads`) and every tag (`refs/tags`);
   - every stash entry, listed with `git stash list --format=%H`, plus each stash''s index parent (`<stash>^2`) and untracked-files parent (`<stash>^3`, when present).

   For each reachable commit, writes each rabbit''s patch to a temporary `.diff` file (opened with `encoding="utf-8"` and `newline=""`), creates a fresh temporary index file (path from `tempfile.mktemp(suffix=".idx")`), runs `GIT_INDEX_FILE=<tmp> git read-tree <commit>^{tree}`, then runs `GIT_INDEX_FILE=<tmp> git apply --cached --check -R <patch_file>`. Deletes the temporary index and patch files in a `finally` block. Any successful `--check` adds `(ref name, rabbit_id)` to `rabbit_refs` and is a failure.

3. **Count mismatch.** Compares `counted_back_count` (`len(drill.rabbits)` loaded from the drill record JSON on disk) against `planted_count`. Does not re-parse the spec file. A difference is a failure.
### `replay.py`

`replay(repo: Path, base_commit: str, diff_folder: Path, seeds: list[int], out: Path) -> tuple[DrillRecord, HeadcountReport]`

The `HeadcountReport` is the real report returned by `run_headcount`. It is returned alongside the record and is not added to the drill record JSON, so the on-disk format is unchanged. Tests assert on this returned report.

Steps, in order:

1. Resolve `base_commit` to its full 40-character SHA with `git rev-parse <commit>^{commit}`, before any worktree is created. The resolved SHA goes in the drill record.
2. Collect every `.diff` file under `diff_folder`, sorted lexicographically. Each is named `<rabbit_id>.diff` with a matching `<rabbit_id>.json` rabbit record in the same folder. A missing `.json` raises `ValueError`. Each `.diff` is read with `open(path, encoding="utf-8", newline="")`; any `.diff` replay writes uses the same two arguments.
3. Create a `DrillLedger`. For each `(arm, seed)` pair, call `drill.run_gate_with_baseline(...)` with all rabbits. That call runs the clean baseline once and caches it in `ledger.baseline_answers`. If the baseline is not green, it records `DID_NOT_RUN` for every rabbit in that arm and seed without creating a mutant worktree. Otherwise it runs the remaining rabbits.
4. Every worktree (baseline and mutant) is removed in a `finally` block inside `run_gate_with_baseline`; replay wraps the whole loop in its own `try/finally` that removes any path in `ledger.worktree_paths` still present.
5. Build the `DrillRecord` (`reviewer_answers_present=False`, `baseline_answers`, `worktree_paths` and `planted_count` from the ledger) and write it to `out` with `encoding="utf-8"`.
6. Read the record back from `out`, call `run_headcount(repo, record)`, and let `HeadcountError` propagate, so a mismatch fails loudly. Return `(record, report)`, where `report` is the `HeadcountReport` returned by that call, only after the headcount returns.

The CLI shim `main()` in this module uses `argparse` to expose `replay <repo> <base-commit> <diff-folder> --seeds 0 1 2 --out <path>`. `redrabbit/__main__.py` calls `main()`, so the supported invocation is `python -m redrabbit replay ...`. `main()` is also wired into `pyproject.toml` as a `[project.scripts]` entry point. A `HeadcountError` makes the CLI exit non-zero.
---

## Correctness properties

Each property below is covered by a Hypothesis suite in `tests/test_properties.py`. All suites that call git or pytest use `@settings(max_examples=10, deadline=None)`.

### P-1: Every planted rabbit is accounted for by the headcount

For any list of `Rabbit` objects whose patches are drawn from valid unified diffs applied to a real temporary git repository, `run_headcount` returns a `HeadcountReport` with `planted_count == counted_back_count == len(rabbits)`, `leftover_worktrees == []` and `rabbit_refs == []`, provided the rabbits were planted and the worktrees were cleaned up. The property asserts on the returned report. Hypothesis generates varied patch sets and promise id lists.

### P-2: After clean-up, no ref reaches a rabbit tree

After `WorktreeManager.remove()` completes on every worktree created during a Hypothesis-generated drill run, `run_headcount` returns a report whose `rabbit_refs` is empty, meaning no ref in the repository accepts `git apply --check -R` for any of the applied patches. This exercises the interaction between `worktree.py` and `headcount.py` on real git repos created with `tempfile.mkdtemp()`.

### P-3: Rabbit record round-trip

For any `Rabbit` instance constructed from Hypothesis-generated strings (rabbit_id, promise_id, patch text, patch_id hex, claim, situation, status), `rabbit_from_dict(rabbit_to_dict(r)) == r`. No git or file system access required; runs quickly with the default `max_examples`.

### P-4: Replay produces answers that match the stored drill record

Run replay once and write drill record R to disk; read R back from disk; run replay again with R's base_commit, the same diff folder and R's seeds; compare every new answer with the answer stored in R, keyed by (rabbit_id, arm, seed). This property uses `@settings(max_examples=10, deadline=None)` and real git repos.

### P-5: Parser does not raise on arbitrary text

For any string generated by Hypothesis (printable ASCII, varied line counts), `parse_requirements` returns a `ParseResult` where every promise's `source_line` is a valid 1-based index into the input lines, every `promise.text` is a subsequence of the original lines, and no exception is raised. Uses default `max_examples`.

### P-6: WorktreeManager creates and removes cleanly

For any valid commit SHA in a Hypothesis-generated real git repository, `WorktreeManager.create()` returns an existing path that is not inside the repo, and `WorktreeManager.remove()` leaves no trace on disk and no entry in `git worktree list`. Uses `@settings(max_examples=10, deadline=None)`.

### P-7: Gate verdict is consistent with exit code

For any `GateAnswer` whose `exit_code` is 0 and `tests_executed > 0`, the verdict is `ESCAPED`; for `exit_code` 1 and `tests_executed > 0`, the verdict is `CAUGHT`; for any `DID_NOT_RUN` answer, `tests_executed` is 0 or `exit_code` is in `{2, 3, 4, 5}` or `exit_code` is `None`. This is a pure in-memory property over generated `GateAnswer` instances; uses default `max_examples`.

### P-8: DrillRecord answers keyed by rabbit_id, never by promise_id

For any `DrillRecord` round-tripped through JSON, every key in `answers` has the form `(rabbit_id, arm, seed)` where `rabbit_id` matches a `rabbit_id` in `drill.rabbits`. Uses default `max_examples`.

---

## Error handling conventions

- Parser errors are always returned as `ParseWarning` objects, never raised as exceptions.
- `WorktreeManager` raises `WorktreeError` (subclass of `OSError`) on git subprocess failure or OneDrive path detection, with the stderr text or reason included in the message.
- `SeededPytestGate` never raises; failures are encoded in the `GateAnswer.verdict` field.
- `run_headcount` returns a `HeadcountReport` on success. `HeadcountError` is raised (not returned) because a failed headcount is a programming error that must stop the drill immediately.
- `replay()` raises `ValueError` for a missing or unreadable `diff_folder`, or for any `.diff` file without a matching `.json` rabbit record.

---

## Threading and process model

The engine is single-threaded. Each drill step (create worktree, run gate, remove worktree) is sequential. Parallelism, if any, is the caller's responsibility and is not part of this spec.

---

## Encoding and platform notes

- Every `open()` call passes `encoding="utf-8"`.
- Every read and write of a `.diff` file uses `encoding="utf-8"` and `newline=""`, so `\r\n` is never translated.
- Every subprocess call passes `encoding="utf-8", errors="replace"`, except when passing patch data as bytes (which uses `text=False`).
- Path handling uses `pathlib.Path` throughout. String conversion to `str(path)` is done only at the subprocess boundary.
- Before calling `tempfile.mkdtemp()`, the engine resolves `tempfile.gettempdir()` and rejects it with `WorktreeError` if any path component matches `"OneDrive"` (case-insensitive on Windows, case-sensitive on Linux). Nothing is created on disk when the check fails.

---

## What this spec does not cover

The following are explicitly out of scope and belong to later specs:

- The planter (generating and applying mutations).
- The witness test harness (held-out tests proving each rabbit).
- The hardener (verifying that mutations survive the clean suite).
- The Kiro reviewer gate (headless agent invocation).
- The HTML or Markdown report renderer.
- Any application-level orchestration in `apps/line/` or `apps/inspector/`.
