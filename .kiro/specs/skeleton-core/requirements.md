# Requirements: skeleton-core

## Overview

This spec covers the reusable engine (`redrabbit` package in `skeleton/`) that all Red Rabbit applications share. It delivers the seven primitives that every drill needs: a promise parser, the rabbit data record, a worktree manager, a seeded pytest gate, a drill record, a headcount safety check, and a replay command. No gate that plants mutations, no Kiro reviewer, and no HTML report are part of this spec.

---

## Acceptance Criteria

### Promise parser

1. **[AC-1] Single promise per numbered criterion**
   WHEN the parser reads a `requirements.md` file, it SHALL return one `Promise` per numbered acceptance criterion; AND it SHALL never split a criterion across multiple promises, even when the criterion text contains several clauses joined by semicolons, `AND`, or similar connectives.

2. **[AC-2] Promise id from source label**
   WHEN a numbered criterion carries an explicit bracket label (e.g. `[AC-3]`) in the source, the parser SHALL use that label verbatim as the promise id; AND WHEN no bracket label is present, the parser SHALL use the bare number (e.g. `3`) as the promise id.

3. **[AC-3] Verbatim promise text**
   WHEN the parser extracts a promise, the promise text SHALL be every line that belongs to that criterion, reproduced verbatim with no normalisation, trimming, or reformatting; AND the original line endings (CRLF, CR or LF) SHALL be kept between the lines of the text (the line break that ends the criterion is not part of it).

4. **[AC-4] Source line recorded**
   WHEN the parser extracts a promise, it SHALL record the 1-based line number in the source file at which that criterion begins. Lines are separated by CRLF, CR or LF only; other characters that `str.splitlines` treats as breaks (for example form feed or U+2028) do not start a new line.

5. **[AC-5] Both fixture formats parsed**
   WHEN the parser is given `sample-a.md` (plain numbered list, no bracket labels), it SHALL parse all six promises with ids `1`–`6`; AND WHEN it is given `sample-b.md` (bracket labels `[AC-1]`–`[AC-5]`), it SHALL parse all five promises with ids `AC-1`–`AC-5`.

6. **[AC-6] Unparseable content reported, not dropped**
   WHEN the parser encounters content inside the Acceptance Criteria section that it cannot classify as a numbered criterion, it SHALL add a `ParseWarning` to the result describing the offending lines and their line numbers; AND it SHALL still return all promises it could successfully parse; AND it SHALL never silently discard any line from the Acceptance Criteria section. Only indented lines (lines starting with at least one whitespace character) continue a criterion; an unindented non-header line inside the Acceptance Criteria section SHALL produce a `ParseWarning`. The one exception is a sub-heading (a line starting with three or more `#` followed by whitespace) and a horizontal rule (a line of three or more `-`): each ends the current criterion without a warning. The `requirements.md` of this spec SHALL parse with zero warnings.

7. **[AC-7] Empty or missing Acceptance Criteria section**
   WHEN a `requirements.md` file contains no Acceptance Criteria section, the parser SHALL return an empty promise list and one `ParseWarning` whose message describes the missing section. WHEN the section is present but empty (contains only blank lines), the parser SHALL return an empty promise list and zero warnings.

---

### Rabbit record

8. **[AC-8] Rabbit record fields**
   WHEN a rabbit record is created, it SHALL carry exactly these fields: `rabbit_id` (unique string per rabbit, e.g. a UUID or sequential slug; two rabbits may share the same `promise_id`), `promise_id` (string), `patch` (unified-diff string), `patch_id` (non-empty lowercase hex string, the first whitespace-separated field of the output of `git patch-id --stable` run on the whole patch), `claim` (single-line string, containing neither CR nor LF, describing what the planter did), `situation` (string describing what code situation the patch targets), and `status` (one of the literal strings `"planted"`, `"witnessed"`, `"failed"`). Loading a rabbit whose `patch_id` is not lowercase hex or whose `claim` contains CR or LF SHALL raise `ValueError`.

9. **[AC-9] JSON round-trip**
   WHEN a rabbit record is serialised to JSON and then deserialised, the resulting object SHALL be equal to the original in every field.

---

### Worktree manager

10. **[AC-10] Detached worktree under temp**
    WHEN the worktree manager creates a worktree, it SHALL resolve `tempfile.gettempdir()` and reject it with `WorktreeError` if any path component starts with `"OneDrive"` (so `OneDrive - Org` counts; case-insensitive on Windows, case-sensitive on Linux), or if the resolved temp directory is the repository or lies inside it, before calling `tempfile.mkdtemp()`; nothing shall be created on disk when a check fails; AND it SHALL create the worktree under the system temp directory (`mkdtemp(dir=<resolved temp directory>)`); AND it SHALL use a detached HEAD pointing to the given commit; AND it SHALL never create a worktree inside the repository directory.

11. **[AC-11] Patch applied cleanly**
    WHEN a patch is supplied to the worktree manager at creation time, it SHALL apply the patch to the working tree so that the patched files are present and readable before the first test is run. The patch SHALL be piped to `git -c core.autocrlf=false apply` on stdin as bytes (`patch.encode("utf-8")`, `text=False`), unchanged. WHEN the patch does not apply, the manager SHALL remove the worktree and raise `PatchApplyError` (a `WorktreeError`) carrying the git error text.

12. **[AC-12] Git invocations use argument lists**
    WHEN the worktree manager calls git, it SHALL do so via argument lists (a `list` passed to `subprocess.run` or equivalent); AND it SHALL never use `shell=True`.

13. **[AC-13] Removal is idempotent**
    WHEN the remove method is called on an already-removed worktree, it SHALL return without raising an exception. The implementation SHALL check whether the path exists on disk first: if the path is already gone, it runs `git worktree prune` and returns; otherwise it runs `git worktree remove --force` then `git worktree prune`.

14. **[AC-14] Removal leaves no trace**
    WHEN the remove method completes, the worktree directory SHALL not exist on disk; AND git SHALL not list the worktree in `git worktree list`.

---

### Seeded pytest gate

15. **[AC-15] Two arms**
    WHEN the gate is invoked, it SHALL support exactly two arms: `"examples"` (adds `-m "not hypothesis"` to the pytest command) and `"full"` (runs the whole suite with no marker filter); AND any other arm SHALL raise `ValueError`; AND the gate SHALL run pytest with the import roots of the worktree prepended to `PYTHONPATH`, before any existing value, where an import root is every directory inside the worktree that contains a `pyproject.toml` or `setup.py` (the worktree root first when it has one), so that the code under test is imported from the worktree and never from the original checkout.

16. **[AC-16] Hypothesis seed**
    WHEN the gate is invoked, it SHALL pass `--hypothesis-seed=N` to pytest, where `N` is the integer seed supplied by the caller.

17. **[AC-17] Baseline check before mutant**
    WHEN a rabbit is about to be tested for a given arm and seed, the function `run_gate_with_baseline` in `redrabbit/drill.py` (the baseline owner, used by replay) SHALL first run the same arm and seed against the clean base commit in its own dedicated worktree; AND `run_gate_with_baseline` SHALL cache the baseline result for each `(arm, seed)` pair so it is run at most once per pair; AND WHEN the baseline run is not green (exit code non-zero, or zero tests executed), every rabbit answer for that arm and seed SHALL be `DID_NOT_RUN` without running any mutant; AND the drill record SHALL store the baseline `GateAnswer` for each `(arm, seed)` pair in a dedicated `baseline_answers` field; AND replay SHALL obtain every baseline and mutant answer by calling `run_gate_with_baseline`, which cleans up the baseline worktree in a `finally` block before running the mutants and never creates a mutant worktree when the baseline is not green; AND WHEN a rabbit's patch does not apply to the clean base commit, `run_gate_with_baseline` SHALL answer `DID_NOT_RUN` for it, record the git error for that `rabbit_id` in the ledger (`plant_errors`), and not count the rabbit as planted; AND a rabbit skipped because the baseline is not green SHALL be recorded as skipped (`skipped_ids`).

18. **[AC-18] Answer vocabulary**
    WHEN the gate produces an answer for a rabbit, the answer SHALL be exactly one of three values: `CAUGHT` (the test suite exits with code 1 and at least one test was executed), `ESCAPED` (the test suite exits with code 0 and at least one test was executed), or `DID_NOT_RUN`.

19. **[AC-19] DID_NOT_RUN conditions**
    The gate SHALL record `DID_NOT_RUN`, and SHALL never record `ESCAPED`, when any of the following conditions holds: pytest exits with code 2 (collection error due to import failure or syntax error); pytest exits with code 3 (internal crash); pytest exits with code 4 (usage error); pytest exits with code 5 (no tests collected); a timeout expires; or zero tests are executed. A test counts as executed only when its JUnit testcase passed, failed or errored; skipped and deselected tests do not count, so an all-skipped suite has zero executed tests and is `DID_NOT_RUN`.

20. **[AC-20] Gate metadata**
    WHEN the gate produces an answer, it SHALL also record: the full pytest command list (including both the `--collect-only` command and the full run command) as a list of lists of strings, the exit code (or `null` on timeout), the seed, the wall-clock duration in seconds, the number of tests selected by the marker filter (from the collect pass), the number of tests actually executed (from the JUnit XML), and the ids of any failing tests (from the JUnit XML).

21. **[AC-21] Seed-override warning**
    WHEN the gate collects the test suite and finds any test decorated with `@seed(...)`, or any `hypothesis.settings` call with `derandomize=True`, or any settings profile registered or loaded in `conftest.py`, it SHALL add a `SeedWarning` to the gate result naming those tests; AND it SHALL still run and score normally.

---

### Drill record

22. **[AC-22] Drill record fields**
    WHEN a drill completes, it SHALL produce a JSON file containing: `base_commit` (full 40-character lowercase hex SHA resolved via `git rev-parse <commit>^{commit}`; loading any other value raises `ValueError`), `spec_file` (path string) and `spec_hash` (hex SHA-256 of the spec file contents; a replay has no spec file, so it stores the diff folder path in `spec_file` and, in `spec_hash`, the SHA-256 of the diff texts in lexicographic file-name order joined by `"\n"`), every rabbit record (each carrying a `rabbit_id`), every gate answer indexed by `(rabbit_id, arm, seed)`, `baseline_answers` (a dict of `(arm, seed)` → `GateAnswer` for each baseline run), `worktree_paths` (list of every worktree path the drill created), `planted_count` (the number of distinct rabbits successfully planted, that is, whose patch applied), `plant_errors` (rabbit_id to the error of a patch that did not apply), `skipped_rabbit_ids` (rabbits never planted because every baseline was red), `started_at` and `ended_at` (ISO-8601 strings), the exact commands run (list of lists of strings), and the versions of Python, pytest, Hypothesis, and git used.

23. **[AC-23] Drill record is self-contained**
    WHEN the drill record JSON is read in isolation (without access to the original repository or spec file), it SHALL contain enough information to understand what was run, what was found, and what each gate decided.

---

### Headcount

24. **[AC-24] No worktree left**
    WHEN the headcount runs at the end of a drill, it SHALL verify that every worktree the drill created has been removed. The drill record SHALL store the path of every worktree it created (`worktree_paths: list[str]`); the headcount SHALL fail if any path in `worktree_paths` is still registered in `git worktree list --porcelain` OR still exists on disk, comparing `Path.resolve()` of both sides to handle mixed slash styles. A path registered but missing on disk fails; a path on disk but not registered fails. WHEN any worktree remains, it SHALL fail the drill with a descriptive error.

25. **[AC-25] No ref reaches a rabbit tree**
    WHEN the headcount runs, it SHALL enumerate every commit reachable from HEAD (covered explicitly, including a detached HEAD), every branch, every tag, and every stash entry (including each stash's index parent and untracked-files parent) using `git rev-list`. For each reachable commit, the headcount SHALL check whether a rabbit's patch applies cleanly in reverse (`git apply --cached --check -R`) against that commit's tree, using a fresh temporary index for each commit, kept as `<dir>/index` inside a private `tempfile.TemporaryDirectory` (set as `GIT_INDEX_FILE`) that is deleted when the check ends. WHEN any such check succeeds, the headcount SHALL fail the drill with the ref name and the matching rabbit id.

    `run_headcount` SHALL return a `HeadcountReport` (planted count, counted-back count, leftover worktrees, refs that reach a rabbit) when every check passes, and SHALL raise `HeadcountError` on any mismatch.

26. **[AC-26] Rabbit count matches**
    WHEN the headcount runs, it SHALL verify that the number of rabbit records stored in the drill record (re-read from disk) equals the `planted_count` stored in that same drill record (the number of distinct rabbits successfully planted), not counting rabbits listed in `skipped_rabbit_ids`; AND WHEN the counts differ, it SHALL fail the drill with both numbers and with the recorded `plant_errors`.

---

### Replay command

27. **[AC-27] CLI invocation**
    WHEN the replay command is invoked as `python -m redrabbit replay <repo> <base-commit> <diff-folder> --seeds 0 1 2 --out <path>`, it SHALL locate every `.diff` file under `<diff-folder>` (each named `<rabbit_id>.diff` with a matching `<rabbit_id>.json` rabbit record in the same folder), check out `<base-commit>` as a detached worktree, run both arms for each seed for each diff, and write the drill record to `<path>`; AND it SHALL then call the headcount and fail loudly (non-zero exit) on a mismatch; AND the replay function SHALL return the drill record together with the `HeadcountReport` that the headcount returned. Every read and write of a `.diff` file SHALL use `encoding="utf-8"` and `newline=""`. Replay SHALL compute each rabbit's `patch_id` with `git patch-id --stable` on the loaded `.diff` (which must be in `git diff` format with a `diff --git` header, otherwise `ValueError`); a non-empty `patch_id` in the JSON record that differs from the computed one SHALL raise `ValueError`, and an empty or missing one is replaced. Replay SHALL remove and prune every worktree it created through `WorktreeManager.remove(path, repo)`, so none stays registered with git, even one whose directory is already gone.

28. **[AC-28] Reviewer answers excluded**
    WHEN replay writes its drill record, it SHALL not include any reviewer (Kiro agent) answers; AND the drill record format SHALL make clear that reviewer answers are absent.

29. **[AC-29] Replay reproducibility**
    WHEN the same `<base-commit>` and the same set of diffs are replayed with the same seeds on the same machine, the pytest answers for each `(rabbit_id, arm, seed)` triple SHALL be identical to those in the original drill record (assuming no changes to test code or dependencies).
