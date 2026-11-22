# redrabbit.mcpserver

The Line_Server: a stdio MCP server, standard library only, that lets an agent run
a Red Rabbit drill through tools and no shell. Later tasks of the `wiring` spec add
the server loop, the tools and the install probe to this document.

## Contents

| File | Job |
|---|---|
| `consts.py` | Protocol versions, wait limits, line and path limits. |
| `protocol.py` | Line codec: `encode_line`, `decode_line`, `is_request_id`, the bounded `LineReader`, response builders and the error codes. |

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