# Kiro hook payload fixtures

One file per `tool_name`: `fs_write.json`, `str_replace.json`, `read_file.json`, `execute_pwsh.json`. Each is the `payload` object (the JSON a `PreToolUse` hook receives on stdin) taken from `../captured-payloads.jsonl`. Owner paths in both the capture and these fixtures use the synthetic root `C:\rr-fixture\capture`.

Captured with kiro-cli 3.4.0 on Windows 11, on 18 Nov (2026). Source notes: `red-rabbit-driver/p3/capture-facts.md`.

Facts the containment design relies on:

- **K1.** `tool_name` values seen: `fs_write` (`path`, `text`), `str_replace` (`path`, `oldStr`, `newStr`, `replace_all`), `read_file` (`path`, `offset`, `limit`), `execute_pwsh` (`command`, `description`, `cwd`, `run_in_background`, `timeout`). Listing and searching went through `execute_pwsh`; there is no separate list or grep tool. The payload also carries `session_id`, `cwd` and `hook_event_name`.
- **K2.** Workspace hooks (`.kiro/hooks/*.json`) fire under `--agent`, including for writes that are later refused.
- **K3.** Permission rules: deny beats allow, so `allow "pkg/**"` plus `deny "**"` refuses everything. What works is one allow-only rule for `fs_write` on the write root, with `fs_write` not named in `--trust-tools`. Any other write is refused in non-interactive mode. Shell is refused with `{capability: shell, match: ["*"], effect: deny}`.
