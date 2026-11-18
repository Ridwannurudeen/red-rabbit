# Technology Rules

## Language and dependencies

- Python 3.12. Standard library plus `pytest` and `hypothesis==6.150.0` only.
- Pin Hypothesis to 6.150.0. Newer releases ship a native DLL that Windows Smart App Control blocks.
- Use the existing `.venv`. Never install or upgrade packages.

## I/O conventions

- Every `open()` call passes `encoding="utf-8"`.
- Every file write passes `encoding="utf-8"`.
- Subprocesses are invoked with argument lists (never `shell=True`) and pass `encoding="utf-8", errors="replace"`.

## Worktree placement

- Throwaway worktrees are created under the system temp directory (e.g. `tempfile.mkdtemp()`).
- Never create worktrees inside the repository or anywhere under OneDrive.

## Hypothesis settings

- Any Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`.
- No test starts kiro-cli.

## Platform

- Windows 11 with PowerShell is the primary platform.
- Linux must also work.
