# apps/line/line

The Python package `line`: the slice drill as an application. Run it with `python -m line` when `skeleton` and `apps/line` are on `PYTHONPATH`.

| File | What it holds |
|---|---|
| `__main__.py` | The entry point: calls `cli.main`. |
| `cli.py` | The argument parser (it raises `UsageError`, so a refused line runs nothing), the `drill_namespace`, `plant_namespace` and `render_namespace` builders that apply the defaults, `run` and `main`. |
| `commands.py` | `run_drill`, `run_plant` and `run_render`: one call each into `drillcmd.run_drill`, `planter.cli.run_plant` and `rendercmd.run_render`. An exception the engine does not handle becomes one `line: error:` line and exit code 1. |
| `defaults.py` | The default gates, seeds, `--kiro-cli` prefix and `--per-promise`, the output file names and the exit codes. A test compares them with the engine's. |
| `acceptance.py` | The planter acceptance checker (moved here from `acceptance-planter-sample-b/check_acceptance.py`), the check of the committed rabbit set, and the builders of the runbook command lines. It reads files only. |

Every input check (repo, spec, gates, seeds, rabbits, reviewer agent, per-promise count) stays in the engine. The parser here only has to accept what the engine's own parser accepts; a property test holds the two together.

The package imports the engine's `drillcmd`, `rendercmd`, `planter.cli`, `manifest`, `parser` and `inputs` and nothing else from it. The engine never imports this package.
