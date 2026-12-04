# Requirements Document

## Introduction

This spec adds the live drill: a visitor of the hosted report picks one of the six promises of the self-drill exhibit, edits the real parser function that the promise covers to plant a bug, presses Run, and within seconds sees whether each live test gate CAUGHT the change or let it ESCAPE, with the evidence. It also adds a one-click Codespaces dev container so that anyone can use the full command line.

The live drill runs arbitrary code that a stranger typed. Its security is therefore the first requirement of the feature and is written as a threat model in `design.md`. Each threat has a control and each control has a test.

The live drill never replaces a record. Every recorded figure on the site still comes from a committed record through the builder. A live result is labelled "Live run, not a committed record" and is never stored.

### Background

- The exhibit is `apps/line/exhibit-self/`. `pin.json` holds the pin `51296d916ca671e0e1fbe711e9657ae0b956eec3`, the spec, the pinned files and `after_setup`, the Kiro-hardened `test_parser.py`.
- The recorded gates run pytest through `skeleton/redrabbit/_gate_boot.py` with `--hypothesis-seed=0` and, for the `examples` arm, `-m "not hypothesis"`. The `full` arm runs without `-m`. A test gate's verdict is its `full` arm's, as `linepage.py` states. The records used Python 3.12.3, pytest 9.2.0 and hypothesis 6.150.0.
- `gate.verdict_for` maps a pytest exit code to a verdict: 0 with at least one executed test is ESCAPED, 1 is CAUGHT, anything else is DID_NOT_RUN.
- The six recorded rabbits (`sc-rabbit-1` to `sc-rabbit-6`) each change one top-level function of `skeleton/redrabbit/parser.py` and only that function: `_scan` (AC-1, AC-3, AC-4, AC-6), `_legacy_id` (AC-2) and `parse_requirements` (AC-7).
- The hosted site is static. Its Content-Security-Policy is `default-src 'none'` with a hash for each inline script, and the Output_Scan refuses any absolute URL except two sanctioned anchors, any `data-*` attribute and any second script.
- Membership of the `docker` group is root-equivalent on the host. The service that starts containers is therefore small, strict and never builds a docker argument from user input.

### Scope

In scope: `redrabbit.livespan` (pure span code), `apps/livedrill/` (validator, runner, service, gate entry script, image, deploy files, tests), the `drill.html` page and its nav link in the site builder, `.devcontainer/`, the Codespaces section, the rebuilt `docs/`.

Out of scope: running the AI-reviewer gate live (it spends Kiro credits; its recorded result is shown for the built-in rabbits only, labelled as recorded); any contact with the production host (the Driver deploys); any change to a recorded figure, to the privacy allowlist, to redaction or to a scan rule.

## Glossary

- **Promise_Table**: the map from each of the six promise ids to the name of the one top-level function of `parser.py` that its recorded rabbit changes. The Engine derives it from the diffs; nobody types it.
- **Span**: the lines of a top-level function from its `def` line to its last line, as `ast` reports them.
- **Source**: the text that the visitor sends: the full new text of the one editable function.
- **Validator**: the code that accepts or rejects a request body.
- **Runner**: the code that starts one container for one run and returns its single JSON result line.
- **Entry_Script**: the stdlib script inside the image that reads the new `parser.py` from stdin, writes it to the tmpfs, runs both gates and prints the result line.
- **Service**: the HTTP process on `127.0.0.1:8788`.
- **Live_Gate**: one of the two gates run live: `Tests before` (the suite at the pin) and `Tests after` (the suite with Kiro's hardened `test_parser.py`).
- **Context_Dir**: the folder that `python -m livedrill.context` builds from the repository at the pin. It holds the verified pinned files, the after tests, `pytest.ini`, `_gate_boot.py`, the Entry_Script and a manifest. The image is built from it, and the Service reads the pinned `parser.py` from it.

## Requirements

### Requirement 1: The promises and the pinned function

**User Story:** As a visitor, I want the editor to show the real function that my promise covers, so that my change is a change to the real code.

#### Acceptance Criteria

1. THE Engine SHALL derive the Promise_Table by applying each recorded diff to the pinned `parser.py` and naming the one top-level function whose text differs, and SHALL refuse a diff that changes anything outside one top-level function.
2. THE Promise_Table SHALL hold exactly the promise ids `AC-1`, `AC-2`, `AC-3`, `AC-4`, `AC-6` and `AC-7`, and the six rabbits' promise ids SHALL come from `rabbits.json`.
3. THE Context_Dir builder SHALL refuse to write a pinned file whose sha256 differs from `pin.json`, and SHALL refuse the hardened `test_parser.py` whose sha256 differs from `after_setup.test_parser_sha256`.
4. WHEN a promise has a recorded rabbit, THE page SHALL offer that rabbit's version of the function as the text of the button "Load the recorded rabbit".

### Requirement 2: Request validation

**User Story:** As the operator, I want every request checked before any container starts, so that hostile input never reaches docker.

#### Acceptance Criteria

1. THE Service SHALL accept only a JSON object with exactly the keys `promise` and `source`, each a string, in a body of at most 16384 bytes.
2. IF the body is larger than 16384 bytes, THEN THE Service SHALL answer 413 with a fixed message and SHALL NOT read more than 16385 bytes.
3. IF `promise` is not one of the six ids, THEN THE Validator SHALL reject the request with 400 and a fixed message.
4. IF `source` is not valid UTF-8, holds a NUL byte, is longer than 8192 bytes or has more than 200 lines, THEN THE Validator SHALL reject it with 400 and a fixed message.
5. IF `source` does not parse with `ast.parse` as exactly one function definition (no other statement, no decorator, no `async def`, no class), THEN THE Validator SHALL reject it.
6. IF the function's name, its type parameters (names, order, bounds), its arguments (names, kinds, defaults, annotations) or its return annotation differ from the pinned function's, THEN THE Validator SHALL reject it.
7. IF the request is not `POST` with `Content-Type: application/json`, THEN THE Service SHALL answer 405 or 415 with a fixed message.
8. THE Validator SHALL return one fixed message for each rejection class, and no message SHALL repeat any part of the request.

### Requirement 3: Span replacement

**User Story:** As the operator, I want the server to build the file, so that a client can never send a path or a whole file.

#### Acceptance Criteria

1. THE Service SHALL build the new `parser.py` by replacing the Span of the pinned function in the pinned file with the Source.
2. THE new file SHALL differ from the pinned file only inside that Span, and every line before and after the Span SHALL be byte-identical.
3. THE Service SHALL re-parse the new file with `ast.parse` before it runs, and IF it does not parse, THEN it SHALL reject the request as in Requirement 2.
4. THE page SHALL show in the result the diff between the pinned function and the exact text it sent, built by the page from the captured submission, and THE Service SHALL NOT return a diff or any other part of a submission in a response.

### Requirement 4: The container

**User Story:** As the operator, I want each run in a fresh, locked-down container, so that a stranger's code cannot reach the host or another visitor.

#### Acceptance Criteria

1. THE Runner SHALL start each run with `docker run` and exactly these flags: `--rm`, `-i`, `--pull never`, `--log-driver none`, `--network none`, `--read-only`, `--tmpfs /tmp:rw,size=64m,noexec,nosuid,nodev`, `--memory 512m`, `--memory-swap 512m`, `--cpus 1`, `--pids-limit 128`, `--user 65534:65534`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--ulimit nofile=256:256`, `--ulimit core=0`, a `--label`, a `--name` and the image reference.
2. THE Runner SHALL NOT pass `--privileged`, `--cap-add`, `--security-opt` other than `no-new-privileges`, `--volume`, `--mount`, `-v`, a device, a published port, `--pid host`, `--net host`, a Docker socket, or any host path.
3. THE container name SHALL be one of two installation-owned slot names, each `rrdrill-` and 32 lower-case hexadecimal characters from `secrets.token_hex`, kept in a slot file across restarts, and no other part of the argument list SHALL vary between runs.
4. THE Runner SHALL pass the new `parser.py` only on the container's standard input, and the Runner SHALL NOT place any request-derived string in any argument, environment variable or file name.
5. WHEN a run exceeds 60 seconds, THE Runner SHALL kill the `docker run` process, run `docker rm -f <name>`, and report DID_NOT_RUN with the reason "timeout".
6. THE Runner SHALL read at most 262144 bytes of the container's output, and WHEN the output is longer, it SHALL kill the run and report DID_NOT_RUN with the reason "output too large".
7. WHEN the Service starts, THE Runner SHALL remove every container that carries its label and SHALL bind only after a successful relist with empty output. AFTER each gate, THE Runner SHALL force-remove the slot's container and SHALL reuse the slot (for the next gate or another run) only after a successful exact-name listing with empty output; IF that is not confirmed, THEN THE Service SHALL keep the slot taken, close admission and end with a nonzero status.

### Requirement 5: The gates inside the container

**User Story:** As a visitor, I want the live answer to match the recorded answer for the recorded rabbits, so that I can trust the live drill.

#### Acceptance Criteria

1. THE Candidate_Worker (`entry.py`) SHALL apply the second layer, send one status frame, then read the new `parser.py` once from standard input as one frame (at most 65536 bytes) and serve one `parse_requirements` call at a time over length-prefixed UTF-8 JSON. THE worker SHALL hold no test, no pytest and no verdict.
2. THE trusted Grader SHALL run outside the container, once for each gate, as a fresh process with `pytest==9.2.0` and `hypothesis==6.150.0` and the exhibit's `pytest.ini`, in the full arm with seed zero, and SHALL install a shim as `redrabbit.parser.parse_requirements` that sends the text to the worker and rebuilds plain pinned record objects from the checked reply.
3. THE tree of `Tests before` SHALL hold the pinned `test_parser.py`, and the tree of `Tests after` SHALL hold the hardened `test_parser.py`; every other file SHALL be a pinned file. THE Grader SHALL read both from the verified Context_Dir.
4. THE Grader SHALL keep the collected test ids and the setup, call and teardown outcome of each in memory. A gate is complete only with the pinned number of distinct ids (28 or 42), one completed call for each, successful setup and teardown, no skip and no transport fault: all calls passing is ESCAPED, a failing call is CAUGHT, and everything else is DID_NOT_RUN. A frame over 1 MiB, more than 16 MiB of traffic in a gate, a duplicate key, an extra field or a wrong type SHALL be a transport fault.
5. THE verdict SHALL travel on a pipe that only the Grader holds. THE Runner SHALL start a fresh candidate container for each gate, run the gates one after the other, and relay only parser requests and replies between the container and the Grader. A candidate that exits, prints or writes files SHALL NOT change a verdict.
6. FOR each of the six recorded rabbits, THE live verdict of each Live_Gate SHALL equal the recorded verdict of that gate's `full` arm and the failing test ids SHALL equal the recorded ones.
7. THE Grader SHALL run with `PYTHONDONTWRITEBYTECODE=1`, a minimal environment and a memory-backed scratch folder for pytest, Hypothesis and temporary files.

### Requirement 6: The second layer

#### Acceptance Criteria

1. WHERE the kernel supports Landlock, THE Entry_Script SHALL, before it starts any gate, set `no_new_privs` and apply the Red Rabbit Landlock module (`guarddrill.linuxiso.landlock`) with read and execute on the system folders and the pinned tree, and write rights on the tmpfs only.
2. WHERE the kernel supports seccomp, THE Entry_Script SHALL apply the Red Rabbit seccomp module (`guarddrill.linuxiso.seccomp`) before it starts any gate.
3. THE result SHALL state for each layer whether it was applied, its ABI where it has one, or why it was unavailable, and an unavailable layer SHALL NOT change any container flag.

### Requirement 7: The service

#### Acceptance Criteria

1. THE Service SHALL use only the Python 3.12 standard library, SHALL listen on `127.0.0.1:8788` only, and SHALL refuse to bind another address.
2. THE Service SHALL answer `GET /api/health` with `{"ok": true}` and `POST /api/drill` as in Requirement 2, and any other path with 404.
3. THE Service SHALL run at most 2 runs at once and hold at most 8 waiting requests, and WHEN both limits are full, it SHALL answer 503 with a fixed retry message and a `Retry-After` header. THE Service SHALL decode and validate at most 2 requests at once, before the run limits, and SHALL answer 503 with the same fixed message and `Retry-After` beyond that. nginx SHALL hold at most 12 drill uploads at once across all clients (`limit_conn`, status 429) and SHALL end a body that is idle for 10 seconds.
4. THE Service SHALL never store a submission, and it SHALL log one line for each run with only the time, the promise, the verdicts, the duration and the number of bytes of the source, with no address, no header and no source.
5. THE Service SHALL set a read timeout on each connection, SHALL answer every request with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`, and SHALL send no CORS header.
6. IF the Runner raises or the container's output is not one valid result line, THEN THE Service SHALL answer 502 with a fixed message and no detail of the failure.

### Requirement 8: Output scrubbing

#### Acceptance Criteria

1. THE Service SHALL build public diagnostics only from fixed reasons, the pre-source layer status and the trusted collected test ids, SHALL show "The test failed on this submission." for a failing call, and SHALL drop assertion text, exception messages, worker strings and path fragments. Every remaining text SHALL be capped, with control characters other than newline replaced by a space.
2. THE page SHALL write every result string with `textContent` and never with `innerHTML`.

### Requirement 9: The image

#### Acceptance Criteria

1. THE image SHALL be built from `python:3.12-slim` with a base reference that the Driver can pin by digest with a build argument.
2. THE image SHALL hold neither pytest nor Hypothesis (the Grader holds them), SHALL copy the Context_Dir at build time only, and SHALL run as user 65534 with no network at run time.

### Requirement 10: The deploy files

#### Acceptance Criteria

1. `apps/livedrill/deploy/livedrill.service` SHALL be a systemd unit for the dedicated user `rrdrill` with `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes` and `SupplementaryGroups=docker`.
2. `apps/livedrill/deploy/nginx-snippet.conf` SHALL proxy `location = /api/drill` to `127.0.0.1:8788`, allow `POST` only, set `client_max_body_size 16k`, `client_body_buffer_size 32k`, `client_body_in_file_only off`, a memory-backed `client_body_temp_path`, `proxy_buffering off` and `proxy_cache off`, and rate-limit at 6 requests per minute per address with a burst of 3; `/api/health` SHALL allow `GET` only; both locations SHALL set `access_log off` and `error_log /dev/null crit`.
3. `apps/livedrill/deploy/README.md` SHALL give the exact commands for the Driver and the CSP change. It SHALL require a full clone of the branch or a branch bundle, the preflight `git cat-file -e` of the pinned commit before a fresh Context_Dir is built, the grader's Python 3.12 environment from `requirements-image.txt`, its memory-backed scratch and the slot file.
4. THE deploy README SHALL state that the `docker` group is root-equivalent.

### Requirement 11: The page

**User Story:** As a judge, I want a page where I plant a bug and watch the gates answer.

#### Acceptance Criteria

1. THE site builder SHALL write `drill.html`, linked in the navigation of every page as "Drill it", with a promise picker that lists each promise's id and spec text.
2. THE page SHALL show an editor made of a plain `<textarea>` with a monospace font, a line-number gutter and a diff preview, and SHALL use no third-party editor library.
3. THE page SHALL hold the pinned function of each promise and the recorded rabbit's version, both read from the pinned commit and the diffs by the builder.
4. WHEN the visitor presses Run, THE page SHALL show a running state, post `{"promise", "source"}` to a relative `api/drill` and show for each gate CAUGHT, ESCAPED or DID NOT RUN with the reason, the failing test names, the first lines of the first assertion error, the time taken and the diff that ran.
5. THE page SHALL label the result "Live run, not a committed record", and below it state in one sentence per state what CAUGHT, ESCAPED and DID NOT RUN mean.
6. THE page SHALL show the recorded verdicts of the three gates for the selected promise, labelled as recorded, taken from the records through the builder, and SHALL show the reviewer gate's recorded result for the built-in rabbit only.
7. WHILE JavaScript is off, THE page SHALL say that the live drill needs JavaScript and link to the recorded results (`line.html`) and to the Codespaces section.
8. THE page SHALL be keyboard operable, SHALL meet AA contrast on every surface and SHALL have no horizontal scroll at 320 or 390 pixels.
9. IF the service does not answer, THEN THE page SHALL say that the live service is not reachable and leave the editor usable.

### Requirement 12: Site rules

#### Acceptance Criteria

1. THE page SHALL hold exactly one inline script, and the builder SHALL hash it into the page's Content-Security-Policy, which SHALL add `connect-src 'self'` for this page only.
2. THE script SHALL hold no URL other than the relative `api/drill`, no `eval`, no `innerHTML`, no storage and no `document.write`.
3. THE Output_Scan, the privacy allowlist, Redaction and the digit rules SHALL stay as they are, and the site SHALL build with `--check` exit 0 with the CI site command unchanged.
4. THE inline script bodies of every other page SHALL keep the hashes pinned in `test_report_site5.py`.

### Requirement 13: Codespaces

#### Acceptance Criteria

1. THE repository SHALL hold `.devcontainer/devcontainer.json` for Python 3.12 whose `postCreateCommand` creates a `.venv` from `requirements-dev.txt`.
2. THE README and `how.html` SHALL hold a "Try it in Codespaces" section with the exact commands to run the self-drill, re-check the records and run the site `--check`.
3. IF the Output_Scan forbids an absolute link on the page, THEN THE page SHALL give the steps in words and the README SHALL hold the button.

### Requirement 14: Tests

#### Acceptance Criteria

1. THE tests SHALL cover every rejection path of the Validator, the span replacement, the Service with a fake runner (the queue limit, 503, timeouts, the result shape, the log content), the exact docker argument list and the proof that no user string reaches it.
2. THE tests SHALL run the Entry_Script for all six recorded rabbits in a temporary folder on Linux and compare each live answer with the record, and SHALL skip with a stated reason where Linux is missing.
3. THE tests SHALL cover `drill.html`: escaping, no external request, the inline script count and hash, a byte-exact `--check`, and the JavaScript-off text.
