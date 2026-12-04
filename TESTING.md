# Testing RedRabbit

This page is for judges. It has one button, one command, the line to expect, and a live check. The [README](README.md) has the full story.

## Run it in a browser tab

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/Ridwannurudeen/red-rabbit)

The codespace builds Python 3.12 and a `.venv`, and sets `PYTHONPATH`. Nothing is installed on your machine. Wait for the terminal, then run:

```bash
python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py
```

The test replays the six recorded planted changes through the live grader and compares each verdict, each failing test name and each count with the committed record. It needs no Docker, no Kiro login and no network.

## What you should see

```text
15 passed in 49.14s
```

The count is 15 tests. The seconds vary by machine. Measured on Linux (Ubuntu 24.04 under WSL 2, Python 3.12.3, fresh clone, one pytest process): 15 passed in 49.14s, 50.3 seconds of wall time including interpreter start. A codespace may take longer on its first run.

On Windows 11 the same file gave `14 passed, 1 skipped in 196.53s`. The skipped test is the Landlock check, which needs Linux. The time varies between runs (137.97s on a second run).

## Check the live drill

1. Open <https://redrabbit.watch/drill.html>.
2. Choose **AC-2**.
3. Select **Load the recorded rabbit**, then select **Run**.
4. **Tests before** should say `ESCAPED`. **Tests after** should say `CAUGHT` and name `skeleton/tests/test_parser.py::test_ac2_bracket_label_used_verbatim_case_preserved`.

The planted change is recorded. The test run is live, and the response is labelled "Live run, not a committed record". If the page is down, the [recorded results](https://redrabbit.watch/drill.html#recorded) show the same verdicts. The Kiro reviewer verdict on that page is a saved answer, not a live run.

## What is tested where

| Platform | Where it runs | Status | Notes |
|---|---|---|---|
| Windows 11, local | PowerShell, `.venv`, Python 3.12 | Offline tests pass. Native isolation unfinished. | The command above gave 14 passed, 1 skipped. Native Windows isolation for Guard Drill does not pass and fails closed: hook rules are reported `DID NOT RUN` and nothing is started. |
| Linux, local | Ubuntu 24.04 under WSL 2 | Passes. | The command above gave 15 passed. Guard Drill's bubblewrap isolation runs here, and the recorded Guard Drill ran here. |
| Linux, CI | GitHub Actions, `ubuntu-latest`, four shards | Configured. Result not checked from this page. | Checks bubblewrap isolation. See the Actions tab of the repository for the current result. |
| macOS, CI | GitHub Actions, `macos-latest`, four shards | Configured. Portable tests only. Result not checked from this page. | No local macOS run exists. |

Windows is not the primary platform. The Windows row says what runs there, not that the project is finished there.

## More

- Other checks: `python -m pytest -q apps/line/tests/test_exhibit_self.py` re-checks the exhibit files against the pin.
- The suites and their run times are under Tests in the [README](README.md#tests).
- Limits, including who wrote what, are under [Honest limits](README.md#honest-limits).
