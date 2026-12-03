# redrabbit.mcpserver

The Line_Server: a stdio MCP server, standard library only, that lets an agent run
a Red Rabbit drill through tools and no shell. Later tasks of the `wiring` spec add
the server loop, the tools and the install probe to this document.

## Contents

| File | Job |
|---|---|
| `consts.py` | Protocol versions, wait limits, line and path limits. |
| `protocol.py` | Line codec: `encode_line`, `decode_line`, `is_request_id`, the bounded `LineReader`, response builders and the error codes. |
| `allowance.py` | The Metadata_Only_Allowance: `checkbox_transition_only`, `metadata_allowance`. |
| `linetools.py` | The Line tools and `build_line_server`. |
| `__main__.py` | Entry point of the Line_Server (`redrabbit-mcp`). Takes no arguments. |

## Line tools

The Line_Server (`redrabbit-mcp`, or `python -m redrabbit.mcpserver`) lists these
tools and no Guard tool. Every argument is checked in a fixed order before anything
runs, and a failed check is a Tool_Error that starts no child and writes no file.

| Tool | Arguments | What it does |
|---|---|---|
| `drill` | required `repo`, `spec`, `rabbits`; optional `out`, `gates`, `seeds`, `reviewer_agent`, `criteria`, `require_clean`, `task`, `confirm_credits`, `wait_seconds` | Starts `python -m redrabbit drill` as a Job and waits up to `wait_seconds` (default 20, at most 120). |
| `drill_status` | required `job_id`; optional `wait_seconds` | Waits for a Job of this process and returns its answer. A finished Job answers the same every time. |
| `task_promises` | required `repo`, `spec`, `task` | Splits the `_Requirements:` line of one task in the working-tree `tasks.md` into `matched` criterion ids and `unmatched` tokens. |
| `map` | required `record` | Returns the text Promise_Map of a stored drill record. Writes no file, starts no child. |
| `plant` | see the planter spec | Listed only when `importlib.util.find_spec("redrabbit.planter")` finds the module and `plantool.py` exists. |

Rules of `drill`:

- The default gates include `reviewer`, which starts `kiro-cli` and costs credits. Such
  a call needs `confirm_credits` to be the JSON boolean `true`, else the answer is
  `NOT STARTED:` and nothing is created. Leave `reviewer` out of `gates` to run free.
  The tool decides "costs credits" with the engine's `inputs.gates_spend_credits`, the
  same predicate the drill command line uses, and a confirmed call starts its child with
  `--confirm-credits`, because `python -m redrabbit drill` refuses such a gate list
  without that flag.
- `criteria` keeps only the matching entries of `rabbits.json` in a temporary
  Rabbit_Folder, removed when the Job ends. Ids are checked against the
  Requirements_File at `HEAD`. If no rabbit names any of them the answer is
  `NOT TESTED:` and no child starts.
- `require_clean` (default false): any change refuses with `NOT STARTED:` and up to 20
  paths, except the Metadata_Only_Allowance, which needs `task`.
- Every answer holding a `job_id` carries `out`, `record`, `record_written`,
  `metadata_only_allowance` and, for `drill`, `repo_head` (12 characters) and
  `repo_dirty`.
- The summary of a finished Job is built from `<out>/drill-record.json`, never from the
  child's text. The code drilled is the code at `HEAD`, so commit the implementation
  changes of a task before the task is marked complete.
- There is no `kiro_cli`, `command`, `env` or `shell` argument.
- Exit code 3 means at least one gate had a red baseline. The Job returns `failed`
  with a `NOT RATED` notice identifying the affected gates. The drill writes the
  record and maps before it exits.

## Install notes

```
python -m pip install --user <path>\skeleton
python -m redrabbit.mcpserver.probe redrabbit-mcp
```

On Windows the user Scripts folder joins the `PATH` that the IDE sees only after a
restart. Until then, use the absolute path of the console script in the MCP
configuration and in the probe. On Linux `~/.local/bin` is normally on the `PATH`.
The server takes no argument: any argument prints one usage line to standard error and
exits with code 2.

## Metadata_Only_Allowance

`require_clean` refuses any change, except one: the checkbox line of the identified
task in `<spec folder>/tasks.md` going from `[ ]` or `[-]` to `[x]`, nothing else
changed. `metadata_allowance` runs only `git status --porcelain=v1 -z
--untracked-files=all` and `git show HEAD:<path>`. It gives an allowance only for
exactly one entry, status ` M`, the path `<spec folder>/tasks.md`. Staged, renamed,
deleted, untracked and merge states give none.

Two refusals are safe by design (the call is refused, never wrongly allowed):

- **Line-ending conversion.** The file is compared byte for byte after splitting on
  LF only, so a `tasks.md` that git converts between LF and CRLF (for example
  `core.autocrlf` or `.gitattributes` `eol`) shows every line as changed and gets no
  allowance.
- **Staged checkbox change.** A checkbox change already added to the index has status
  `M ` (or `MM`), not ` M`, so it gets no allowance. Unstage it
  (`git restore --staged <path>`) and the allowance applies.

## Wire format

- One message is one UTF-8 JSON object followed by one LF. No CR and no embedded LF.
- U+2028 and U+2029 are escaped by hand on output.
- A request line over 1 048 576 bytes is discarded and answered with -32600.
- Error codes: -32700 parse, -32600 invalid request, -32601 unknown method,
  -32602 invalid params, -32002 `server not initialized`.
- A request id is a JSON string or integer. Booleans, floats, null, objects and
  arrays are not ids.

## Install check: the Handshake_Probe

```
python -m redrabbit.mcpserver.probe <command> [args...]
```

The probe is a client. It resolves `<command>` with `shutil.which`, starts it with an
argument list (no shell), sends `initialize` (protocol `2025-06-18`), then
`notifications/initialized`, then `tools/list`, closes standard input and waits up to
30 seconds for exit code 0. It prints the server name and version, the protocol
version, one `tool:` line per tool, then `PASS`, or one `problem:` line per failure
then `FAIL`.

- Exit codes: 0 pass, 1 probe failed, 2 usage (no command).
- Failures: command not found, a standard output line that is not one JSON object,
  a Protocol_Error answer, a `tools/list` answer without `tools`, a line that does not
  arrive within 15 seconds, an early exit or a non-zero exit code.
- If the command is not found, pass the absolute path of the console script
  (`where.exe redrabbit-mcp` on Windows, `command -v redrabbit-mcp` on Linux).
- The servers take no argument and have no `--list-tools` mode. This probe is the only
  install check.
- From code: `run_probe(argv, timeout=15.0)` returns a `ProbeResult` (`ok`,
  `protocol_version`, `server_name`, `server_version`, `tool_names`, `problems`).

## Scan tests and the static planning check

`skeleton/tests/test_mcp_scans.py` scans the new modules and tests for `open(` without `encoding=`, the shell flag, the trust-all flag, imports from `apps`, the list-tools flag, `print(` in a Server module (the probe is exempt) and the kiro-cli argument in `childcmd.py`.

It also holds the tuple `PLANTER_OFF_LIMITS` and checks the paths that the plan declares as created or edited (the declaration lines of the wiring `tasks.md` and the "Edited files" table of the design). That static planning check detects a wrong declaration in the plan only. It cannot detect an actual edit to an existing off-limits file. The actual-edit check is the Driver trial T12, a `git diff --name-only` comparison on the wiring lane.
