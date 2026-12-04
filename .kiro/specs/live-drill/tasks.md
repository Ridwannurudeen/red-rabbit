# Implementation Plan: live-drill

## Overview

Implementation language: Python 3.12. Standard library, `pytest` and `hypothesis==6.150.0` only. The existing `.venv` is used and nothing is installed.

Rules for every task:

- Every `open()` and every file write passes `encoding="utf-8"`. Files are UTF-8 with LF line endings. Subprocesses use argument lists, never `shell=True`, with `encoding="utf-8", errors="replace"` unless the output is bytes.
- No test starts `kiro-cli`, contacts a network host or touches the production host. Throwaway folders go under `tempfile.mkdtemp()`.
- The skeleton never imports from `apps/`. `apps/livedrill` imports `redrabbit.livespan`.
- Any Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`.
- Every task is required.

## Tasks

### 1. The shared span code

- [x] 1.1 Implement `skeleton/redrabbit/livespan.py`
  - `top_level_function`, `replace_span`, `apply_unified_diff`, `promise_functions`, `signature_key`.
  - _Requirements: 1.1, 1.2, 3.1, 3.2_

- [x] 1.2 Test the span code in `skeleton/tests/test_livespan.py`
  - The result differs from the pinned file only inside the span; each of the six recorded diffs maps to its function; a diff that changes two functions is refused.
  - _Requirements: 1.1, 3.2_

### 2. The service

- [x] 2.1 Create `apps/livedrill/` with `config.py`, `pin.py` and `context.py`
  - The Context_Dir builder verifies every pinned file against `pin.json`.
  - _Requirements: 1.3, 9.2_

- [x] 2.2 Implement `validator.py` and test every rejection path
  - _Requirements: 2.1 to 2.8, 3.3_

- [x] 2.3 Implement `runner.py` and test the exact argument list
  - Includes the timeout kill, the output cap and the startup sweep, with a fake process.
  - _Requirements: 4.1 to 4.7_

- [x] 2.4 Implement `scrub.py` and `service.py` and test with a fake runner
  - The queue limit, 503, timeouts, the result shape and the log content.
  - _Requirements: 3.4, 7.1 to 7.6, 8.1_

### 3. The gate entry script and the image

- [x] 3.1 Implement `entry.py` (the Entry_Script) with the two layers
  - _Requirements: 5.1 to 5.7, 6.1 to 6.3_

- [x] 3.2 Write the `Dockerfile` and `requirements-image.txt`
  - _Requirements: 9.1, 9.2_

- [x] 3.3 Test the Entry_Script on Linux for the six recorded rabbits
  - The live answer of each gate equals the record.
  - _Requirements: 5.6, 14.2_

### 4. The deploy files

- [x] 4.1 Write `deploy/livedrill.service`, `deploy/nginx-snippet.conf` and `deploy/README.md`, and test them
  - _Requirements: 10.1 to 10.4_

### 5. The page

- [x] 5.1 Add the `connect-src` option and `drill.html` to the shell and the nav
  - _Requirements: 11.1, 12.1_

- [x] 5.2 Implement `report/livepage.py` and its script, and load its inputs in the command
  - _Requirements: 1.4, 11.2 to 11.9, 12.2_

- [x] 5.3 Add the styles to the Stylesheet and check contrast and widths
  - _Requirements: 11.8_

- [x] 5.4 Rebuild `docs/` and check `--check` exits 0
  - _Requirements: 12.3, 12.4_

- [x] 5.5 Test the page in `skeleton/tests/test_report_drill.py`
  - _Requirements: 14.3_

### 6. Codespaces

- [x] 6.1 Add `.devcontainer/devcontainer.json`, the README section and the how page section
  - _Requirements: 13.1 to 13.3_

### 7. The Driver's task

- [x] 7.1 Run every test file, one process each, and write `REPORT.md`
  - _Requirements: 14.1 to 14.3_

### 8. Fix round R1 (FIX-PLAN-R1)

- [x] 8.1 Replace the candidate pytest with a parser worker and the length-prefixed wire format (item 1a)
  - `entry.py`, `wire.py`, `test_livedrill_wire.py`.
  - _Requirements: 5.1, 5.4_

- [x] 8.2 Add the trusted grader (item 1b)
  - `grader.py`, `test_livedrill_grader.py`.
  - _Requirements: 5.2 to 5.4_

- [x] 8.3 Connect the production path: a candidate container and a grader for each gate (item 1c)
  - `runner.py`, `__main__.py`, the Dockerfile and runbook; six rabbits match both records, 28/28 and 42/42.
  - _Requirements: 5.5 to 5.7, 9.2, 14.2_

- [x] 8.4 Keep visitor content out of storage, logs and HTTP responses (item 2)
  - No `diff` in the response, the page builds it from `sent`; fixed diagnostics; nginx `access_log off`, `error_log /dev/null crit`, in-memory bodies; canary tests; `docs/` rebuilt.
  - _Requirements: 3.4, 7.4, 8.1, 10.2_

- [x] 8.5 Hold capacity until container absence is established (item 3)
  - Two persistent slot names, confirmed release, closed admission and exit 3 on uncertainty, confirmed start-up recovery.
  - _Requirements: 4.3, 4.7_

- [x] 8.6 Bound slow uploads and validation (item 4)
  - nginx aggregate upload cap and body timeout; two validation permits; the nginx cases are in `test_livedrill_acceptance.py`.
  - _Requirements: 7.3, 10.2_

- [x] 8.7 Start the candidate container with `--log-driver none` (item 5)
  - _Requirements: 4.1_

- [x] 8.8 Include the Python 3.12 type parameters in the signature key (item 6)
  - _Requirements: 2.6_

- [x] 8.9 Remove the band beneath the stats on drill.html and rebuild `docs/` (item 7)
  - _Requirements: 11.8, 12.3, 12.4_

- [x] 8.10 Document the deployment prerequisites and test them from a local branch bundle (item 8)
  - _Requirements: 10.3, 10.4_

- [x] 8.11 Run every test file, one process each, on Windows and in WSL, and write `REPORT.md`
  - _Requirements: 14.1 to 14.3_

- [x] 9.1 Hold admission through confirmed cleanup (R2 item 2)

- [x] 9.2 Make the supervisor own grader scratch (R2 item 1)

- [x] 9.3 Reject malformed replies before awarding a verdict (R2 item 3)

- [x] 9.4 Keep health bodies and AST warnings out of storage (R2 item 4)

- [x] 9.5 Prove the two nginx limits independently (R2 item 5)

- [x] 9.6 Keep the forgery test inside pytest scratch (R2 note)

- [x] 10.1 Bound relay shutdown after a reap timeout and hold the slot (R3 item 1)

- [x] 10.2 Keep health bodies out of storage whatever the headers say, HTTP/1.1 and HTTP/2 (R3 item 2)

- [x] 10.3 Make the eleventh-request 503 test deterministic (R3 note)

- [x] 10.4 Run every live-drill test file, one process each, on Windows and in WSL, and write `REPORT.md`
