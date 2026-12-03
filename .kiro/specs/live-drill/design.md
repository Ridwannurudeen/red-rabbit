# Design Document

## Overview

The live drill has four parts.

1. `skeleton/redrabbit/livespan.py` holds the pure code that is shared by the site builder and the service: finding a top-level function, replacing its span, applying a recorded diff and deriving the promise table. The skeleton never imports from `apps/`, so the shared code lives here and the application imports it.
2. `apps/livedrill/` is the service: the validator, the container runner, the HTTP server, the gate entry script that runs inside the container, the Context_Dir builder, the Dockerfile and the deploy files.
3. `skeleton/redrabbit/report/livepage.py` builds `drill.html`: the promise picker, the editor, the recorded figures and the one inline script.
4. `.devcontainer/` and the Codespaces section.

```
browser ── POST api/drill ──> nginx (limit_req, 16k, POST only)
                               └─> Service 127.0.0.1:8787 (user rrdrill, group docker)
                                     validate ─> replace span ─> queue (2 running, 8 waiting)
                                     └─> docker run ... rr-livedrill (stdin: new parser.py)
                                           Entry_Script (user 65534, tmpfs only)
                                             landlock + seccomp (second layer)
                                             gate "Tests before"   python -P _gate_boot.py ... (25 s)
                                             gate "Tests after"    python -P _gate_boot.py ... (25 s)
                                           one JSON line on stdout
                                     <─ scrub, cap, shape ─ answer JSON
```

### Design decisions

| # | Decision | Reason |
|---|---|---|
| D1 | The client sends the function only. The server builds the whole `parser.py`. | A client path or file would be a write primitive. |
| D2 | The new file goes into the container on standard input. The Entry_Script writes it to the tmpfs. | No bind mount, no host path, no volume. |
| D3 | The docker argument list is a tuple of constants plus one random name. | User input in docker arguments is a root-equivalent injection (the service user is in the `docker` group). |
| D4 | The two live gates are the `full` arm of the recorded gates. | A test gate's verdict is its `full` arm's (`linepage.py`), so the live answer can be compared with the record. |
| D5 | The Promise_Table is derived from the diffs by `livespan.promise_functions`. | No hand-typed map that could drift from the records. |
| D6 | The page carries the pinned and recorded function texts in hidden `<textarea>` elements. | The scan refuses `data-*` attributes and a second script, and a `<textarea>` holds text that the redaction already covers. |
| D7 | The relative URL `api/drill` is used, with `connect-src 'self'`. | It works at the site root and fails closed (service not reachable) on a static host. |
| D8 | The AI-reviewer gate is not run live. | Each run would spend one-time Kiro credits. Its recorded result is shown for the built-in rabbits, labelled as recorded. |
| D9 | The second layer uses the repository's own `landlock.py` and `seccomp.py`, copied into the image, and applies them when the kernel allows. | The brief asks for the Red Rabbit boundary where possible and forbids weakening the flags to get it. `bwrap` cannot run inside the default seccomp profile, so it is not used. |

## Architecture

### Trust boundaries

| Boundary | Trusted side | Untrusted side |
|---|---|---|
| Internet to nginx | nginx | the visitor |
| nginx to Service | Service | request bytes |
| Service to docker | the constant argument list | the Source (stdin only) |
| container to host | the host kernel | everything inside the container |

### Ordering rules

1. nginx limits first. The Service then reads at most 16385 bytes and validates before it queues anything.
2. The Service acquires a run slot only after validation. A queue of 8 waiting requests holds already validated requests, so a flood of invalid requests costs no container.
3. The Runner starts the container, writes the stdin, closes it, and reads the output with a byte cap and a deadline.

## Components and Interfaces

### Module list

| Module | Role |
|---|---|
| `redrabbit.livespan` | `top_level_function(source, name)`, `replace_span(original, name, new_text)`, `apply_unified_diff(original, diff)`, `promise_functions(original, diffs)`, `signature_key(node)` |
| `livedrill.config` | the limits, the port, the image name, the fixed messages |
| `livedrill.pin` | `load_pin(context_dir)`: the pinned `parser.py` text and the Promise_Table |
| `livedrill.validator` | `validate(body: bytes, pin) -> Request`, `Rejected(status, code)` |
| `livedrill.runner` | `docker_argv(name)`, `DockerRunner.run(parser_bytes) -> bytes`, `sweep()` |
| `livedrill.scrub` | `scrub_text`, `shape_result` |
| `livedrill.service` | `Gate` (slots and queue), `Handler`, `serve(host, port, runner, pin)` |
| `livedrill.entry` | the Entry_Script, standard library only, copied into the image as `/opt/rr/entry.py` |
| `livedrill.context` | `python -m livedrill.context --repo . --out build/ctx` |

### Interfaces

```
POST /api/drill   {"promise": "AC-1", "source": "def _scan(...): ..."}
  200 {"ok": true, "promise": "AC-1", "function": "_scan", "label": "Live run, not a committed record",
       "seconds": 3.1, "diff": "--- pinned ...", "layers": {"landlock": "...", "seccomp": "..."},
       "gates": [{"id": "before", "name": "Tests before", "verdict": "CAUGHT", "reason": "",
                  "failing": ["skeleton/tests/test_parser.py::test_x"], "first_error": "...",
                  "selected": 28, "executed": 28, "exit_code": 1, "seconds": 0.9}, {"id": "after", ...}]}
  400 {"ok": false, "error": "<fixed message>"}   413 / 415 / 405 / 404 / 502
  503 {"ok": false, "error": "<fixed message>"} + Retry-After
GET  /api/health  200 {"ok": true}
```

### The docker argument list

```
docker run --rm -i --pull never --name rrdrill-<32 hex> --label rrdrill=1
  --network none --read-only --tmpfs /tmp:rw,size=64m,noexec,nosuid,nodev
  --memory 512m --memory-swap 512m --cpus 1 --pids-limit 128
  --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges
  --ulimit nofile=256:256 --ulimit core=0
  rr-livedrill:<tag>
```

No `--security-opt seccomp=...` is given, so Docker's default seccomp profile applies. No mount of a host path, no `--init` (it bind-mounts a host binary), no published port, no Docker socket.

### The candidate worker and the trusted grader (fix round R1, item 1)

The candidate container runs no pytest. `entry.py` is a parser worker:

1. Apply the second layer (`no_new_privs`, Landlock, seccomp) and send one status frame, before any source arrives.
2. Read the validated `parser.py` once as one frame, load it as `redrabbit.parser` next to the pinned package.
3. Serve one `parse_requirements(text)` call at a time. A reply holds only promises (`id`, `text`, `source_line`) and warnings (`message`, `lines`); a parser exception is the one tag `parser_exception`.

Frames (`wire.py`) are a 4-byte big-endian length and strict UTF-8 JSON: at most 1 MiB, checked before allocation; at most 16 MiB in a gate; no duplicate key, no extra field, no wrong type, bounded collections; one request outstanding, the reply echoes its number.

`grader.py` runs outside the container, one fresh process for each gate, with the pinned pytest and Hypothesis, the exhibit's `pytest.ini`, the full arm and seed zero. It replaces `redrabbit/parser.py` in its tree by a shim that sends the text to the worker and rebuilds plain pinned record objects. An in-memory plugin keeps the collected ids (after `-k`) and each setup, call and teardown outcome. A gate is complete only with the pinned count of distinct ids, one completed call each, successful setup and teardown, no skip and no transport fault. All passing is ESCAPED, a failing call is CAUGHT, everything else (EOF, protocol error, timeout, a missing observation, an exit code that disagrees) is DID_NOT_RUN, even if pytest caught the transport exception. A transport fault is sticky.

The Runner starts, for each gate in turn, a fresh candidate container and a fresh grader with separate pipes, relays only frames between them, and reads the verdict from the grader's standard error, which the candidate never holds. The 25-second gate and 60-second run deadlines stay. No writable mount is shared. The grader's temporary files go to its own scratch folder (`--scratch`, memory-backed in production).

Residual channel: a submission can recognise the public test inputs and return the expected answers. That is a genuine pass on those observations. It can also stop answering, which is DID_NOT_RUN.









### The page

`drill.html` has these sections: the hero line, a "How it works" strip, the picker (a `<select>` of the six promises with a one-line text), the editor, the Run button, the result region (`aria-live="polite"`), "What this means" (one sentence per state), "Recorded results for this promise" (a table, labelled as recorded) and "Try it in Codespaces". Each hidden `<textarea>` holds one function text: `rr-src-<promise>` for the pinned function and `rr-rab-<promise>` for the recorded one.

The script (one inline body) does: fill the editor on pick, number the lines, compute the diff preview (line LCS, at most 200 lines so it is bounded), post with `fetch`, render the result with `textContent`, and handle keys (Ctrl+Enter runs; Tab is not trapped, so the keyboard user can leave the editor; Escape returns focus to the picker).

## Threat model

| # | Threat | Control | Test |
|---|---|---|---|
| T1 | The visitor's code runs arbitrary Python. | It runs only inside a fresh container. Nothing of the host is reachable. | `test_livedrill_runner.py` (flags), the WSL end-to-end test |
| T2 | Container escape through capabilities or privilege gain. | `--cap-drop ALL`, `no-new-privileges`, user 65534, default seccomp, read-only root, no Docker socket, no device. | flag tests |
| T3 | Network access: scanning the VPS network, exfiltration, SSRF to the cloud metadata address. | `--network none`. The Service has no outbound role. | flag test |
| T4 | CPU, memory and process exhaustion: fork bomb, memory bomb, infinite loop. | `--memory 512m --memory-swap 512m`, `--pids-limit 128`, `--cpus 1`, per gate timeout 25 s, hard 60 s kill and `docker rm -f`. | timeout test with a fake process |
| T5 | Disk exhaustion. | Read-only root, `tmpfs` 64 MB, no bind mount, the tmpfs dies with the container. | flag test |
| T6 | Output flood. | The Runner reads at most 262144 bytes and kills the run; the Entry_Script caps every field; the Service caps text at 2048 characters. | output cap test |
| T7 | Argument injection into docker through the Source or the promise. | The argument list is a constant tuple plus a random hex name. The Source goes to stdin only. | `test_no_user_string_reaches_argv` (hostile strings, property test) |
| T8 | Path injection: the client names a file. | The client sends only a promise id and one function text. The server picks the file. | validator tests |
| T9 | A second statement or an import smuggled in the function text (module-level code runs at import). | The Source must parse as exactly one function definition. The new file is rebuilt and re-parsed. A module-level statement is rejected. | validator tests |
| T10 | A different function (another name, signature) used to change the tests' view. | Name and signature must match the pinned function. | validator tests |
| T11 | Request flood. | nginx `limit_req` 6 per minute per address with burst 3; the Service runs 2 and queues 8, then 503. | service tests |
| T12 | Slow or oversize request bodies. | `client_max_body_size 16k`; the Service reads at most 16385 bytes with a per-connection timeout. | service tests |
| T13 | Cross-site use of the endpoint by another origin. | JSON content type is required, no CORS header is sent, and the page's CSP allows `connect-src 'self'` only. | service tests |
| T14 | Script injection into the page through the result (the code can echo markup). | The page writes every result string with `textContent`. The CSP allows one hashed script only. | page tests |
| T15 | Host paths in output. | No host path is mounted. The Service also replaces known prefixes with tokens. | scrub tests |
| T16 | Storing or logging visitors' code or addresses. | Nothing is stored. The log line has the time, promise, verdicts, duration and byte count. | log test |
| T17 | The docker group is root-equivalent, so a bug in the Service is a host compromise. | The Service is small, stdlib only, takes no user input into any docker argument, runs as `rrdrill` with `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, and listens on loopback. | argv tests, unit file test |
| T18 | The visitor's code forges its own verdict (for example `os._exit(0)`, status-shaped output or a written junit file). | The verdict comes only from the trusted grader's in-memory observations, on a pipe the candidate never holds. A missing call, an early exit or a protocol error is DID NOT RUN. The residual channel is a test-aware parser that answers the public inputs correctly, which is a genuine pass on those observations. | entry, grader, wire tests |
| T19 | A stale or foreign image. | `--pull never` and the image tag named by the Service configuration. | argv test |
| T20 | Leftover containers after a crash. | `--rm`, `docker rm -f` on timeout and a startup sweep of the label. | runner test |

## Data Models

`Request(promise: str, source: str, function: str)`. `Rejected(status: int, message: str)`. `Verdict` is one of `CAUGHT`, `ESCAPED`, `DID_NOT_RUN`; the page writes `DID NOT RUN`.

## Error handling

Every rejection and every internal failure answers with a fixed message from `livedrill.config`. No message holds any part of the request or of an exception.

## Testing strategy

- Pure tests on Windows: `livespan`, the validator, the runner argument list, the service with a fake runner, the scrubber, the page and the builder.
- Linux tests (WSL, Ubuntu 24.04, from a `git archive` copy): the Entry_Script for all six recorded rabbits against the records, with the second layer where the kernel allows it. A docker end-to-end test runs only where a daemon and the image exist and skips with a reason otherwise.
- Site tests read the committed `docs/` and the builder output.

## Fix round R1, items 2 to 8

- Item 2, privacy: the response has no `diff`; the page renders the diff from the pinned function and the captured `sent` text. Diagnostics are fixed reasons and the one text "The test failed on this submission.". nginx logs nothing for the two API locations, keeps bodies in memory (32k buffer, memory-backed temp path) and neither buffers nor caches responses.
- Item 3, cleanup: two slot names in `/var/lib/rrdrill/slots.json`; Docker's name uniqueness fences a delayed create. A slot is released only after `docker rm -f` and an exact-name `docker ps -aq` that succeeds with empty output. An uncertain cleanup holds the slot, closes admission and exits 3; `Restart=on-failure` restarts through `recover()` (label sweep and an empty relist before binding).
- Item 4, ingress: `limit_conn_zone $server_name zone=rrdrill_uploads:1m`, `limit_conn rrdrill_uploads 12`, `limit_conn_status 429` and `client_body_timeout 10s` on `/api/drill` only; the per-address rate limit stays. The Service takes one of two validation permits before JSON decoding and releases it before the run gate.
- Items 5 to 8: `--log-driver none`; the signature key holds the type parameters; drill.html's header (`rr-drill-head`, no bottom margin) is followed by the fallback and the first section (`rr-drill-first`, no top rule, `var(--rr-s4)` top padding at both widths); the runbook adds a full clone or a branch bundle, the pin preflight, the grader's Python 3.12 environment, its memory-backed scratch and the slot file.
