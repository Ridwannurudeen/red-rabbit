# apps/line

Application 1: the slice drill. It plants rabbits (candidate changes), each aimed at one acceptance criterion of a Kiro spec, in throwaway git worktrees and reports which of a project's gates caught each one. The gates are the example tests, the full test suite and a headless Kiro reviewer agent on Kiro's V3 engine.

The app is the Python package `line` in `line/`. It owns the slice drill's command line, its defaults and its acceptance-run helpers, and it does the work by calling public functions of the engine (`skeleton/redrabbit`). The engine never imports it. The spec is `.kiro/specs/line-app/`.

## Run

Put the engine and this app on `PYTHONPATH` (`skeleton` and `apps/line`), install containment in the repository you drill (`python -m redrabbit containment install <repo>`), then:

```
python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --confirm-credits
python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --gates examples full
python -m line render --record <drill-record.json> --out <output folder>
python -m line plant --repo <repo> --spec <spec folder> --out <new folder outside repo>
```

- `drill` runs the gates over a folder of rabbits and writes `drill-record.json`, `promise-map.txt` and `promise-map.html`. Options: `--gates` (default `examples full reviewer`), `--seeds` (default `0`), `--reviewer-agent`, `--kiro-cli`, `--confirm-credits`. The `reviewer` gate starts `kiro-cli` and costs credits, and the default gates include it. So `python -m line drill` costs credits only with `--confirm-credits`: without it, a drill whose gates include `reviewer` prints the plan and the credits line and exits with code 2, having started and written nothing. `--gates examples full` spends no credits and needs no flag. The decision comes from the engine (`redrabbit.inputs.gates_spend_credits`); the app passes the flag through and adds no rule of its own.
- `render` writes the two maps again from a stored record.
- `plant` writes the rabbits from the spec. It starts `kiro-cli` and costs credits, so it prints its plan and exits with code 2 until you add `--confirm-credits`. Options: `--per-promise`, `--promise`, `--controls`, `--kiro-cli`. See `skeleton/redrabbit/planter/README.md`.

Exit code 0 means done, 1 a failure (containment, headcount, cleanup or an unexpected error), 2 a refused command line or input. For `drill`, code 3 means the record and both maps were written, but at least one clean gate baseline was red and that gate was not rated; codes 1 and 2 take precedence. A refused command line prints the usage and one `line: error:` line and runs nothing.

`python -m redrabbit drill|render|plant` is the engine's own entry point. It takes the same options, runs the same code and gives the same exit codes, so existing scripts keep working. `replay`, `live` and `containment` stay there, because Guard Drill and the hardener share them.

### Acceptance helpers

```
python -m line acceptance commands --sample-b <sample B repo>
python -m line acceptance check --plant-exit <code> --drill-exit <code>
python -m line acceptance set
```

- `commands` prints the runbook commands for sample B as JSON argument arrays on Windows and as quoted POSIX shell commands elsewhere. Use the Windows arrays with an argument-list process runner. Its check command uses the same `--plant-out` and `--drill-out` folders as the run commands and the requirements under the selected `--sample-b` spec. Replace the quoted `<folder>` and `<code>` placeholders before running them.
- `check` is the check of the planter acceptance run (the logic that used to sit in `acceptance-planter-sample-b/check_acceptance.py`; that script still works and forwards to it). It finds sample B from the environment variable `RED_RABBIT_SAMPLE_B` after trimming surrounding whitespace, or in the folder `red-rabbit-sample-b` next to this source checkout.
- `set` checks the committed rabbit set in `acceptance-sample-b/` (manifest, diffs, record) with no git and no process.

Outside this source checkout, supply `--folder` to `set`; supply `--plant-dir`, `--drill-dir` and `--requirements` to `check` (or use `RED_RABBIT_SAMPLE_B` for the requirements); and supply `--sample-b`, `--plant-out` and `--drill-out` to `commands` (the environment variable can replace `--sample-b`). Pass `--signoff` to check a sign-off file. The generated sample-set drill needs its rabbit-folder placeholder filled in. Missing source-only defaults are refused with exit code 2.

None of the three starts a process or `kiro-cli`.

## The Kiro power

`power/` is the Kiro power of the slice drill. Its `mcp.json` starts the engine's console script `redrabbit-mcp`, and that server starts each drill as a child process `python -m redrabbit drill` (and `plant`). The power therefore calls the engine's entry point, not the `line` package, and this app changes nothing in it. `python -m line` is the app's own command line for the same work.

## Layering

- `line/` imports from the engine only `drillcmd`, `rendercmd`, `planter.cli`, `manifest`, `parser` and `inputs`, and no name that starts with an underscore.
- `skeleton/redrabbit/` never imports `line`. Guard Drill never imports it either.
- No engine code moved into the app: every engine unit the slice drill uses is also used by the planter, the MCP server, the hardener or an engine test. What the app owns is the parser, the defaults and the acceptance helpers. The reasons, unit by unit, are in `.kiro/specs/line-app/design.md`.

## Contents

- `line/`: the package. See `line/README.md`.
- `pyproject.toml`: project metadata and pytest settings for `apps/line`.
- `tests/`: the tests of the package, of `check_acceptance.py` on canned records and of the exhibit. See `tests/README.md`.
- `acceptance-planter-sample-b/`: the acceptance run of `plant` on sample B: the command lines, the sign-off template and `check_acceptance.py`. The Driver fills it; the `plant/` and `drill/` output folders appear only after that run.
- `acceptance-sample-b/`: the rabbit set of one acceptance run (five diffs, `rabbits.json`), the drill record and the maps that run wrote. It shows the input format.
- `exhibit-cachetools/`: four real bugs that shipped in the open-source cachetools library, as a spec and four rabbits against one pinned commit.
- `power/`: the Kiro power (see above). `docs/`: the post-task hook and the Driver trials.

## Status

The drill runs from source. The offline tests start no `kiro-cli`. You can supply the diffs, or let `plant` write them from a spec.
