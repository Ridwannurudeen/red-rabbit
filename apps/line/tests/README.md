# apps/line/tests

Offline tests of the slice drill app. No test starts `kiro-cli`. Temporary repositories and folders are created under the system temporary directory.

Run them from the repository root with `skeleton` and `apps/line` on `PYTHONPATH`:

```
python -m pytest apps/line/tests -q
```

| File | What it covers |
|---|---|
| `test_line_defaults.py` | The defaults and file names, and their equality with the engine's. |
| `test_line_cli.py` | The parser, refusals, `--help`, and `python -m line` as a child process. |
| `test_line_commands.py` | One engine call per command, exit codes, the real engine offline (`render`, a missing repo, `plant` without `--confirm-credits`), and the drill credit rule passed through: `drill` without `--confirm-credits` exits 2 with the engine's plan and starts no Stand_In `kiro-cli`, with the flag the Stand_In starts, `--gates examples full` runs with no flag, and `python -m line drill` and `python -m redrabbit drill` refuse alike. |
| `test_line_acceptance.py` | The moved checker and its forwarder script, the rabbit set check, the command builders. |
| `test_line_properties.py` | Properties 1 to 9 of `.kiro/specs/line-app/design.md`. |
| `test_line_layout_scan.py` | Import and source scans: the layering and the encoding rules. |
| `test_line_power_pin.py` | The Kiro power still reaches an engine entry point. |
| `test_line_docs.py` | The `python -m line` lines of the READMEs parse, and every documented `drill` line that spends credits (by the engine predicate) carries `--confirm-credits`. |
| `test_line_review_acceptance.py` | Custom output folders, malformed records, stderr, Windows quoting and detached-package defaults. |
| `test_line_acceptance_review_fixes.py` | Diff names whose extension the match returns in another case, row-first set rendering, and the action dispatch by equality. |
| `test_line_review_cli.py` | Usage at the failing command, exit status and interrupts. |
| `test_line_review_docs.py` | Portable Sample B paths in the planter runbook. |
| `test_check_acceptance.py` | `check_acceptance.py` on canned records (loads the script by path). |
| `test_exhibit_cachetools.py` | The cachetools exhibit. |

`_line_support.py` holds the shared helpers (paths, the two parsers, canned records).
