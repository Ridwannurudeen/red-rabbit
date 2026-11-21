# apps/guarddrill/tests

Offline test suite of Guard Drill. It starts no `kiro-cli` process and needs no Kiro login.

- `conftest.py`: fixtures.
- `_support.py`: temporary git repositories with the Engine's containment installed, Stand_In hooks (exit N, crash, sleep), the sentinel `kiro-cli` executable, agent config builders and the Hypothesis strategies.

Temporary folders are created with `tempfile.mkdtemp()`, never inside the repository and never under OneDrive. Any Hypothesis test that calls git, pytest or a hook uses `@settings(max_examples=10, deadline=None)`.
