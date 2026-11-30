# Census tests

Offline tests for `guarddrill.census` (spec: `.kiro/specs/census/`).

- Run with the existing `.venv`: `.venv/Scripts/python -m pytest <files> -q`
  (Windows) or `.venv/bin/python -m pytest <files> -q` (Linux).
- No test starts `kiro-cli`. No test needs a network.
- Hypothesis tests that call git or pytest use
  `@settings(max_examples=10, deadline=None)`.
- Temporary repositories live under the system temp directory, never in the
  repository and never under OneDrive.
- Tests that need real `bwrap` run on Linux only and skip elsewhere.
