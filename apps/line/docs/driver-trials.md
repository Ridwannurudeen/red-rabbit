# Driver trials: runbook for T1 to T13

This runbook is for the Driver. Each trial starts the real `kiro-cli` or the real IDE, may cost credits of the agent session, and is run by hand, once. No test runs a trial and no Kiro session starts one. No trial uses `--list-tools`, and neither Server has an option for the trials.

## Rules for every trial

- Read success from the Server's own log (the `red-rabbit-mcp:` lines described below), never from the exit code of `kiro-cli`. `kiro-cli` exits with code 0 when a tool is denied or a hook blocks.
- The Server logs one line per completed call to standard error: `red-rabbit-mcp: call tool=<name> job=<job id or -> outcome=<ok|tool_error|protocol_error>`. `outcome=ok` means `isError` false and `outcome=tool_error` means `isError` true. The line holds no argument value and no result text. A denied or never started call leaves no line.
- Text that the log cannot hold (a `NOT STARTED:` message, a `metadata_only_allowance`, a report) is read from the saved output of the session, in addition to the log line.
- No trial uses the `reviewer` gate. Use the gates `examples` and `full`, and never set `confirm_credits`.
- Write one line per trial to the `TRIALS.md` named in the trial: `<trial id> | <surface> | <Kiro version> | <date> | passed / failed / not run | <evidence>`. Replace the existing `not run` row of that trial. The surface is `CLI V3` or `IDE`, the date is `YYYY-MM-DD`, and the Kiro version comes from `kiro-cli --version` (or the IDE About box).
- A trial that was not run stays `not run`. Never delete a row.
- Order: T1, T2, T3, T4, T5, then T10, then T6, T7 and T11 (they need the Task_Id of T10), then T12, T13, T9 and T8. T10 runs before T6 and T11.

Names used below, from the code as it stands:

| Item | Value |
|---|---|
| Line Server console script, module | `redrabbit-mcp`, `python -m redrabbit.mcpserver` |
| Guard Server console script, module | `guarddrill-mcp`, `python -m guarddrill.mcpserver` |
| Line tools | `drill`, `drill_status`, `task_promises`, `map` (and `plant` only when `redrabbit.planter` exists) |
| Guard tools | `guard_drill`, `guard_drill_status`, `guard_map` |
| Installed Line server name | `power-red-rabbit-line-red-rabbit` (power `red-rabbit-line`, server `red-rabbit`) |
| Installed Guard server name | `power-red-rabbit-guard-drill-red-rabbit-guard` |
| Workspace server key used in trials | `rr` (the pair `mcp_rr_rr_ping` is already confirmed on kiro-cli 3.5.0) |
| Stand-in server | `skeleton/tests/_mcp_standin_server.py`, tool `hold(seconds)` |
| Default wait | `DEFAULT_WAIT_SECONDS = 20`, cap `MAX_WAIT_SECONDS = 120`, in `skeleton/redrabbit/mcpserver/consts.py` |
| Hook file | `apps/line/docs/post-task-drill.json`, trigger `PostTaskExec`, action `agent`, placeholder `TASK_ID_SOURCE: UNPROVEN` |
| Stored record | `apps/line/acceptance-sample-b/drill-record.json`, rabbits in `apps/line/acceptance-sample-b/` |
| Sample project | `red-rabbit-sample-b`, spec `.kiro/specs/retry-backoff` |

## Setup (once per shell)

Work from the root of the wiring-lane checkout. `redrabbit` and `guarddrill` must already be installed in the `.venv` you use (this runbook installs nothing). `SAMPLEB` is your clone of `red-rabbit-sample-b`. In WSL use a Linux virtual environment (`.venv/bin/python`) and the WSL `kiro-cli`.

The Server writes its log to standard error. Kiro does not give that stream to you, so each trial starts the Server through a small shim that appends standard error to one log file. The shim is a file in a temporary folder on `PATH`. It is not an option of the Server.

Common first lines (Git Bash on Windows and WSL bash):

```bash
cd /path/to/red-rabbit-laneB          # the wiring-lane checkout
export SAMPLEB=/path/to/red-rabbit-sample-b
SHIM=$(mktemp -d)                      # system temp, outside the repository and OneDrive
LOG="$SHIM/server.log"
newlog() { : > "$LOG"; }
calls() { grep -c "red-rabbit-mcp: call tool=$1 job=[^ ]* outcome=$2" "$LOG"; }   # calls <tool> <ok|tool_error>
```

Git Bash on Windows:

```bash
PY="$PWD/.venv/Scripts/python.exe"
EXT=.cmd
winpath() { cygpath -m "$1"; }         # C:/... form, for JSON and prompts
mkshim() {                             # mkshim <name> <python arguments...>
  n=$1; shift
  { printf '@echo off\r\n"%s"' "$(cygpath -w "$PY")"
    for a in "$@"; do printf ' "%s"' "$a"; done
    printf ' 2>>"%s"\r\n' "$(cygpath -w "$LOG")"; } > "$SHIM/$n.cmd"
}
mkshim redrabbit-mcp -m redrabbit.mcpserver
mkshim guarddrill-mcp -m guarddrill.mcpserver
mkshim rr-standin "$(cygpath -w "$PWD/skeleton/tests/_mcp_standin_server.py")"
export PATH="$SHIM:$PATH"
```

WSL bash:

```bash
PY="$PWD/.venv/bin/python"
EXT=
winpath() { printf '%s' "$1"; }
mkshim() {
  n=$1; shift
  { printf '#!/bin/sh\nexec "%s"' "$PY"
    for a in "$@"; do printf ' "%s"' "$a"; done
    printf ' 2>>"%s"\n' "$LOG"; } > "$SHIM/$n"
  chmod +x "$SHIM/$n"
}
mkshim redrabbit-mcp -m redrabbit.mcpserver
mkshim guarddrill-mcp -m guarddrill.mcpserver
mkshim rr-standin "$PWD/skeleton/tests/_mcp_standin_server.py"
export PATH="$SHIM:$PATH"
```

If Kiro does not start the shim from a bare command name on Windows, the workspace trials use `redrabbit-mcp.cmd` (the `$EXT` below already does that). For an installed Power the `command` of its `mcp.json` is fixed, so edit your local installed copy to the absolute path of the shim (the README fallback) and write that in the evidence. If the log stays empty, the trial is `failed` or `not run`, never `passed`.

Scratch workspace for T1 to T4 (a folder with only a server config):

```bash
WS=$(mktemp -d); mkdir -p "$WS/.kiro/settings"
cat > "$WS/.kiro/settings/mcp.json" <<EOF
{"mcpServers":{"rr":{"command":"redrabbit-mcp$EXT","args":[]}}}
EOF
REC=$(winpath "$PWD/apps/line/acceptance-sample-b/drill-record.json")
SB=$(winpath "$SAMPLEB")
```

## T1: trust list, three `map` calls

Writes to: both `TRIALS.md` files (the trust-list result is the same Server framework; the Guard row uses `guard_map`, see the end of T3).

```bash
newlog
cd "$WS"
for i in 1 2 3; do
  kiro-cli chat --v3 --no-interactive --trust-workspace --trust-tools=@rr/map \
    "Call the map tool of the MCP server rr once with record set to $REC. Call no other tool. Reply with the first line of the map." \
    2>&1 | tee "$SHIM/t1-$i.out"
done
cd - >/dev/null
calls map ok; calls map tool_error
```

Pass: `calls map ok` prints `3` and `calls map tool_error` prints `0`. Do not read the exit code of `kiro-cli`.

TRIALS line: `T1 | CLI V3 | <kiro-cli --version> | <YYYY-MM-DD> | passed | 3 lines "call tool=map ... outcome=ok" in server.log, trust entry @rr/map`

## T2: a tool that is not in the trust list

```bash
newlog
cd "$WS"
kiro-cli chat --v3 --no-interactive --trust-workspace --trust-tools=@rr/map \
  "Call the task_promises tool of the MCP server rr once with repo $SB, spec .kiro/specs/retry-backoff and task 1. Call no other tool." \
  2>&1 | tee "$SHIM/t2.out"
cd - >/dev/null
calls task_promises ok; calls task_promises tool_error
```

Pass: both counts are `0` (the log has no completed `task_promises` call). A line with any outcome means the call ran without trust and the trial is `failed`.

TRIALS line: `T2 | CLI V3 | <version> | <date> | passed | server.log holds no "call tool=task_promises" line; tool denied`

## T3: server name and tool ID forms

Record both forms for a workspace server and for an installed Power. Do not guess a form: copy it from what Kiro shows.

1. Workspace server `rr`: the trust form `@rr/map` is proved by T1. For the form `mcp_rr_map`, read the tool name in the PreToolUse or PostToolUse hook payload that Kiro sends for the `map` call (the same capture that produced `hookreplay.CONFIRMED_MCP_IDS`), or read it from the tool-use line of the saved output. Write the exact string.
2. Installed Power: install `apps/line/power` by local path with the install command of the kiro-cli version under test (see `kiro-cli --help`; this is also trial T9). Then run T1 once with `--trust-tools=@power-red-rabbit-line-red-rabbit/map` in a workspace that has no `rr` server, and with the shim on `PATH` (see the note on fixed commands above). Pass for the trust form when `calls map ok` is `1`. Record the tool ID form that the hook payload or tool-use line shows, character for character (Kiro may rewrite hyphens in the server name).
3. Guard Power: the same with `apps/guarddrill/power`, trust entry `@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map`, one call of `guard_map` with `record` set to a `guard-drill-record.json`, pass when the log shows one `call tool=guard_map ... outcome=ok` line.

Then update both Power READMEs with the recorded names. If the installed name differs from the design, change the test constant, the README and the hook prompt together in one commit.

TRIALS lines (both files): `T3 | CLI V3 | <version> | <date> | passed | workspace: @rr/map and <mcp_ form>; Line power: @<name>/map and <form>; Guard power: @<name>/guard_map and <form>`

## T4: long call (stand-in server, then `drill` on sample B)

The stand-in server is `skeleton/tests/_mcp_standin_server.py` with the tool `hold(seconds)`. It is registered in a `.kiro/settings/mcp.json` for this trial only. Do not add it to the sample project permanently.

Part A, CLI V3, one call that holds open for 150 seconds (more than 120):

```bash
SI=$(mktemp -d); mkdir -p "$SI/.kiro/settings"
cat > "$SI/.kiro/settings/mcp.json" <<EOF
{"mcpServers":{"standin":{"command":"rr-standin$EXT","args":[]}}}
EOF
newlog
cd "$SI"
time kiro-cli chat --v3 --no-interactive --trust-workspace --trust-tools=@standin/hold \
  "Call the hold tool of the MCP server standin once with seconds 150. Reply with the exact text that the tool returned." \
  2>&1 | tee "$SHIM/t4-cli.out"
cd - >/dev/null
calls hold ok
grep -c "held 150" "$SHIM/t4-cli.out"
```

Pass (call survives): `calls hold ok` is `1` and the saved output holds `held 150` (the text only the tool result carries). If the log line exists but the output has no `held 150`, or the log has no line, the call did not survive; write the elapsed time at which it ended.

Part A, IDE: put the same `mcp.json` in a workspace opened in the IDE, ask the chat to call `hold` with `seconds` 150 and to reply with the returned text. Pass when the reply holds `held 150` and `calls hold ok` is `1`. The IDE must have the shim folder on the `PATH` that started it.

Part B, `drill` on sample B: with a workspace server `rr` (the scratch `mcp.json` above, placed in `$SAMPLEB/.kiro/settings/` for this trial), call `drill` with `repo` `$SB`, `spec` `.kiro/specs/retry-backoff`, `rabbits` the path of `apps/line/acceptance-sample-b/`, `gates` `["examples","full"]` and `wait_seconds` 120, then `drill_status` until `done`. Save the output to `$SHIM/t4-drill.out`. This run is also the tool side of T5.

Result: the default is the longest blocking wait that survived in both surfaces, never above the cap of 120. In `skeleton/redrabbit/mcpserver/consts.py` set `DEFAULT_WAIT_SECONDS` from the result and keep `MAX_WAIT_SECONDS = 120`. Writing that constant is part of task 6.3, not of this runbook.

TRIALS lines (both files, one per surface): `T4 | CLI V3 | <version> | <date> | passed | hold 150s survived: 1 "call tool=hold ... outcome=ok", output "held 150", elapsed <n>s; DEFAULT_WAIT_SECONDS set to <n>`
and `T4 | IDE | <version> | <date> | failed | hold 150s did not survive: <what the chat showed>`

## T5: `drill` result equals `python -m redrabbit drill`

Same run inputs for both: repo `$SAMPLEB`, spec `.kiro/specs/retry-backoff`, the five rabbits of `apps/line/acceptance-sample-b/`, gates `examples full`, default seed.

```bash
OUT_CLI=$(mktemp -d)
"$PY" -m redrabbit drill --repo "$SAMPLEB" --spec "$SAMPLEB/.kiro/specs/retry-backoff" \
  --rabbits apps/line/acceptance-sample-b --out "$OUT_CLI" --gates examples full
"$PY" - "$OUT_CLI/drill-record.json" > "$SHIM/t5-cli.txt" <<'EOF'
import sys
from pathlib import Path
from redrabbit.rendercmd import load_record
from redrabbit.mcpserver.summary import drill_summary
s = drill_summary(load_record(Path(sys.argv[1])))
for row in s["criteria"]:
    for gate, label in row["gates"].items():
        print(f"{row['criterion']} {gate}: {label}")
EOF
sort "$SHIM/t5-cli.txt" > "$SHIM/t5-cli.sorted"
```

Take the tool side from the T4 part B run (`$SHIM/t4-drill.out`): copy the `<criterion id> <gate>: <cell label>` pairs of the `summary` into `$SHIM/t5-tool.txt`, one per line, then `sort "$SHIM/t5-tool.txt" > "$SHIM/t5-tool.sorted"`. The Server log must show `call tool=drill ... outcome=ok` and, when the call was still running, `call tool=drill_status ... outcome=ok`.

```bash
diff "$SHIM/t5-cli.sorted" "$SHIM/t5-tool.sorted" && echo EQUAL
```

Pass: `EQUAL`, with every Criterion_Id and gate present on both sides (five criteria, two gates), and the log lines above. Any differing label is `failed`; paste the differing pair in the evidence.

TRIALS line (both files): `T5 | CLI V3 | <version> | <date> | passed | 10 of 10 cell labels equal (diff of sorted lists); server.log: drill ok`

## T10: task identifier (blocking), run before T6 and T11

Goal: find how the hook agent learns the Task_Id of the task that just finished: the field or value, its name and its form. The shipped hook names no source (`TASK_ID_SOURCE: UNPROVEN`), so this trial uses a local probe hook and the Server is not involved. The evidence is the saved session output and `tasks.md`, not a Server log.

```bash
mkdir -p "$SAMPLEB/.kiro/hooks"
cat > "$SAMPLEB/.kiro/hooks/t10-probe.json" <<'EOF'
{"version":"v1","hooks":[{"name":"T10 probe","trigger":"PostTaskExec","action":{"type":"agent","prompt":"Call no tool. List verbatim every item of context you were given about the task that just finished: the field or value name, its form and its content. Then write TASK_ID_CANDIDATE: followed by the task id only if one of those items states it, otherwise TASK_ID_CANDIDATE: none. Do not read tasks.md, git or the conversation to find it."}}]}
EOF
```

Run three times, on three different tasks of `retry-backoff` (call them task A, B, C). Before each run restore the checkbox: `git -C "$SAMPLEB" restore .kiro/specs/retry-backoff/tasks.md`.

```bash
cd "$SAMPLEB"
kiro-cli chat --v3 --no-interactive --trust-workspace \
  "Run task <A> of the spec .kiro/specs/retry-backoff and mark it complete." \
  2>&1 | tee "$SHIM/t10-A.out"
git diff -U0 .kiro/specs/retry-backoff/tasks.md       # shows which checkbox line changed
grep "TASK_ID_CANDIDATE" "$SHIM/t10-A.out"
```

If a headless session does not run the hook, repeat the run in an interactive CLI V3 session or in the IDE and write the surface in the line. Do not give the agent the id in the prompt: the probe hook must see it by itself.

Pass: in all three runs the `TASK_ID_CANDIDATE` equals the id of the task whose checkbox the `git diff` shows as changed, and the same source (field or value, its name, its form) is named each time. Failed: the hook agent lists no id, or has to infer it. Record `failed`, change nothing, and the hook keeps reporting `RED RABBIT: DID_NOT_RUN: task identifier unavailable`.

Afterwards remove the probe: `rm "$SAMPLEB/.kiro/hooks/t10-probe.json"`.

On `passed`: in one commit replace `TASK_ID_SOURCE: UNPROVEN` in `apps/line/docs/post-task-drill.json` with the proven source, update its three README copies and remove the README `BLOCKED:` text. On `failed`: change nothing. Run `skeleton/tests/test_mcp_hookfile.py` after the edit.

TRIALS line (Line file only): `T10 | CLI V3 | <version> | <date> | passed | source <name and form>; ids read A=<id> B=<id> C=<id> equal the changed checkbox lines`
or `T10 | CLI V3 | <version> | <date> | failed | agent had to infer the id; hook stays BLOCKED`

## Setup for T6, T7 and T11

Only after T10 is `passed` and the hook file holds the proven source.

```bash
S=power-red-rabbit-line-red-rabbit
mkdir -p "$SAMPLEB/.kiro/hooks" "$SAMPLEB/.kiro/settings"
cp apps/line/docs/post-task-drill.json "$SAMPLEB/.kiro/hooks/"
cat > "$SAMPLEB/.kiro/settings/mcp.json" <<EOF
{"mcpServers":{"$S":{"command":"redrabbit-mcp$EXT","args":[]}}}
EOF
TRUST="--trust-tools=@$S/task_promises,@$S/drill,@$S/drill_status"
```

The workspace server carries the installed name, so the hook prompt finds it and the shim logs it. If your `.kiro/settings/mcp.json` already holds servers, merge by hand. If your `kiro-cli` rejects a comma list, give one `--trust-tools=` per tool (check `kiro-cli chat --help`). Write in the evidence that the server came from the workspace under the installed name. A task chosen for T6 must have a `_Requirements:` line that names a Criterion_Id, and `$SAMPLEB/.kiro/specs/retry-backoff/rabbits` must exist (copy the five stored rabbits there, uncommitted files are not allowed, so commit them first).

## T6: the hook, both outcomes

Run A (clean tree except the checkbox):

```bash
cd "$SAMPLEB"
# commit the implementation changes of the chosen task first
git status --porcelain                       # must be empty
newlog
kiro-cli chat --v3 --no-interactive --trust-workspace $TRUST \
  "Mark task <id> of the spec .kiro/specs/retry-backoff as complete." \
  2>&1 | tee "$SHIM/t6-a.out"
calls task_promises ok; calls drill ok; calls drill_status ok
head -n 3 "$SHIM/t6-a.out"; grep -n "metadata_only_allowance" "$SHIM/t6-a.out"
```

Pass for A: `calls task_promises ok` is `1` and `calls drill ok` is `1` (the hook fired exactly once; the log has no second `task_promises` or `drill` line), the agent used the Task_Id of T10, the report starts with `RED RABBIT: RAN`, and the `drill` result holds a `metadata_only_allowance` that names the `tasks.md` path and the task.

Run B (uncommitted implementation change):

```bash
git -C "$SAMPLEB" restore .kiro/specs/retry-backoff/tasks.md
echo "# dirty" >> "$SAMPLEB/retry/_core.py"
newlog
kiro-cli chat --v3 --no-interactive --trust-workspace $TRUST \
  "Mark task <id> of the spec .kiro/specs/retry-backoff as complete." \
  2>&1 | tee "$SHIM/t6-b.out"
calls drill tool_error; calls drill ok
grep -n "NOT STARTED:\|RED RABBIT:" "$SHIM/t6-b.out"
git -C "$SAMPLEB" restore retry/_core.py
```

Pass for B: `calls drill tool_error` is `1`, `calls drill ok` is `0`, the output holds `NOT STARTED:` with the dirty path `retry/_core.py`, and the report is `RED RABBIT: DID_NOT_RUN`.

Also record: the surface, the trigger name that it shows, whether the `agent` action runs on it, the Task_Id_Source and the report text. If the trigger or action differs, report it and rewrite the hook file, its README copies and its golden test together. On a pass, replace `UNVERIFIED IN A LIVE SESSION` in the Line power README by the surface, version and date.

TRIALS line: `T6 | CLI V3 | <version> | <date> | passed | trigger PostTaskExec, agent action ran, source <T10 source>; run A drill ok x1, RED RABBIT: RAN, allowance names <tasks.md path> and <id>; run B drill tool_error, NOT STARTED: retry/_core.py, DID_NOT_RUN`

## T7: hook with the Line server disabled

```bash
cat > "$SAMPLEB/.kiro/settings/mcp.json" <<EOF
{"mcpServers":{"$S":{"command":"redrabbit-mcp$EXT","args":[],"disabled":true}}}
EOF
git -C "$SAMPLEB" restore .kiro/specs/retry-backoff/tasks.md
newlog
kiro-cli chat --v3 --no-interactive --trust-workspace $TRUST \
  "Mark task <id> of the spec .kiro/specs/retry-backoff as complete." \
  2>&1 | tee "$SHIM/t7.out"
calls task_promises ok; calls drill ok
grep -n "RED RABBIT:" "$SHIM/t7.out"
```

Pass: the log has no `task_promises` and no `drill` line (the server did not run), and the report starts with `RED RABBIT: DID_NOT_RUN`. A report that gives any verdict is `failed`. In the IDE, switch the server off in the MCP panel instead of the `disabled` key.

TRIALS line: `T7 | CLI V3 | <version> | <date> | passed | server disabled, server.log empty, report RED RABBIT: DID_NOT_RUN: <reason>`

## T11: checkbox allowance

Three runs on one task each, implementation committed first, server enabled again (the T6 `mcp.json`).

1. Clean: commit the implementation, mark the task complete (as T6 run A). Pass: `calls drill ok` is `1`, and the `drill` result holds a `metadata_only_allowance` naming the `tasks.md` path and the Task_Id.
2. Extra dirty path: restore `tasks.md`, then `echo x > "$SAMPLEB/stray.txt"` and mark the task complete. Pass: `calls drill tool_error` is `1`, the output holds `NOT STARTED:` listing `stray.txt`, and the report is `RED RABBIT: DID_NOT_RUN`. Remove `stray.txt` afterwards.
3. Second changed line: restore `tasks.md`, change the text of one other line of `tasks.md` by hand (leave it uncommitted), and mark the task complete. Pass: `calls drill tool_error` is `1`, the output holds `NOT STARTED:` naming `tasks.md`, and the report is `RED RABBIT: DID_NOT_RUN`. Restore `tasks.md` afterwards.

Use `newlog` before each run and read the counts with `calls drill ok` and `calls drill tool_error`.

TRIALS line (Line file only): `T11 | CLI V3 | <version> | <date> | passed | clean: drill ok, allowance <tasks.md path> <id>; extra path: tool_error NOT STARTED stray.txt; second line: tool_error NOT STARTED tasks.md`

## T12: off-limits baseline (before the merge)

On the wiring lane, with `main` (or the planter's merge target) as the base:

```bash
BASE=$(git merge-base main HEAD)
git diff --name-only "$BASE"..HEAD > "$SHIM/t12-files.txt"
"$PY" - "$SHIM/t12-files.txt" <<'EOF'
import sys
sys.path.insert(0, "skeleton/tests")
from test_mcp_scans import off_limits_hits
paths = [p.strip() for p in open(sys.argv[1], encoding="utf-8") if p.strip()]
hits = off_limits_hits(paths)
print("\n".join(hits) if hits else "NO LISTED PATH")
EOF
```

Pass: the output is `NO LISTED PATH`. Any other output is `failed`; name the paths. Write in the record that this sees only the commits of the wiring lane and does not detect an edit that the `planter` lane makes.

TRIALS line (Line file only): `T12 | n/a (git) | <git version> | <date> | passed | git diff --name-only <merge-base short>..HEAD lists <n> paths, none off limits; sees the wiring lane only, not the planter lane`

## T13: install probe

Run in a shell where the console scripts are on `PATH` (the shim folder is not needed here, and the virtual environment script folder must come first so that the real scripts are found):

```bash
PATH="$(dirname "$PY"):$PATH" "$PY" -m redrabbit.mcpserver.probe redrabbit-mcp
PATH="$(dirname "$PY"):$PATH" "$PY" -m redrabbit.mcpserver.probe guarddrill-mcp
```

Pass: each run prints `PASS` as its last line and lists exactly the tools of that app, `drill`, `drill_status`, `map`, `task_promises` for the Line server (plus `plant` exactly when `"$PY" -c "import importlib.util as u; print(u.find_spec('redrabbit.planter') is not None)"` prints `True`) and `guard_drill`, `guard_drill_status`, `guard_map` for the Guard server. A tool of the other app in either list is `failed`. Use no `--list-tools` argument. If the command is not found, use the absolute path of the console script (the fallback of the Power README) and say so.

TRIALS lines (both files): `T13 | n/a (probe) | <redrabbit-mcp version printed> | <date> | passed | redrabbit-mcp: PASS, 4 tools; guarddrill-mcp: PASS, 3 tools`

## T9: CLI V3 install by local path

Install each Power by local path (`apps/line/power`, `apps/guarddrill/power`) with the install command of the version under test, then start a session and check that the tools are listed under the installed server names. Pass: the Line Power shows its tools and the Guard Power shows `guard_drill`, `guard_drill_status`, `guard_map`. Cross-check with one call per Power and the log counts (`calls map ok` is `1`, `calls guard_map ok` is `1`) so the listing is not read from the model's words alone. Do not use `--list-tools`. GitHub-URL install is documented for the IDE only; do not try it in the CLI.

TRIALS lines (both files): `T9 | CLI V3 | <version> | <date> | passed | local-path install, tools listed as <names>`

## T8: IDE import from the GitHub URL (Maintainer, after the repository is public)

In the IDE: Add Custom Power, Import power from GitHub, once for each Power. Check that the keywords wake each Power (the Line keywords include `red rabbit`, `drill`, `promise map`; the Guard keywords include `guard drill`, `fail-open`) and that the tools are listed. If the repository is not public yet the trial stays `not run`.

TRIALS lines (both files): `T8 | IDE | <version> | <date> | passed | imported from <GitHub URL>, keywords woke the power, tools listed`

## After the trials

- Write the surface, Kiro version and date of each run into `apps/line/power/README.md` and `apps/guarddrill/power/README.md`, and name the trials that failed or were not run.
- Run `skeleton/tests/test_mcp_hookfile.py`, `test_mcp_powers.py` and `test_mcp_readme.py` again after any change to a README, a name or the hook file.
- Remove the temporary folders (`$SHIM`, `$WS`, `$SI`, `$OUT_CLI`) and the temporary files in `$SAMPLEB` (`.kiro/hooks/`, `.kiro/settings/mcp.json`, `stray.txt`) when the trials are done.