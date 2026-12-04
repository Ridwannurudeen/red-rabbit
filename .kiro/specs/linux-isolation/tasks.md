# Implementation Plan: Linux isolation

## Overview

The implementation is Python 3.12 and follows `requirements.md`, which is the single normative source, and `design.md`, which refines it into modules, signatures and properties. New code goes in the new package `apps/guarddrill/guarddrill/linuxiso/`. New tests go in `apps/guarddrill/tests/census/`, `apps/guarddrill/tests/` and `skeleton/tests/`. Edits of existing files are limited to the list in Requirement 14.3 and the text edits of the spec-delta section of `design.md` (entries 15 to 24).

Groups 1 to 8 are run by the Kiro session. Group 9 is run by the Driver on a real Linux host and never by the Kiro session or the test suite. Code for groups 1 to 8 exists on this branch; the status notes on individual tasks and in Notes state what is not yet complete.

Rules for every task:

- Python standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Install or upgrade nothing. Landlock and seccomp go through `ctypes`.
- Every `open()` and every file write passes `encoding="utf-8"`. Subprocesses use argument lists (never `shell=True`) with `encoding="utf-8", errors="replace"` where they read text. Write files as UTF-8 without a byte order mark.
- Windows 11 with PowerShell and Linux must both work, except the sandbox itself (`bwrap`, Landlock, seccomp: Linux only). Pure modules import on Windows (Requirement 14.5).
- No test starts `kiro-cli`. Every Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`.
- Temporary repositories, worktrees and scratch folders go under the system temp directory, never in the repository and never under OneDrive.
- `guest.py`, `landlock.py`, `seccomp.py` and `bridge.py` import nothing from `guarddrill` or `redrabbit` (they run inside the sandbox).
- No file, comment, README or commit text names an AI tool or assistant as author or source.
- Edit an existing file only as Requirement 14.3 and the spec-delta list allow. Do not edit another spec.

## Tasks

### 1. The pure layers

- [x] 1.1 Create the `guarddrill.linuxiso` package and verify the constants
  - Create `apps/guarddrill/guarddrill/linuxiso/__init__.py` with the constants `MAX_RECORD_BYTES`, `MAX_BRIDGE_BYTES`, `MAX_CHUNK`, `GUARD_OUTPUT_CAP`, `MAX_OUTPUT_RECORDS`, `MAX_PAYLOAD_BYTES`, `REASON_LIMIT` (Data Models, Constants) and `README.md` (the layers, each with the test that proves it).
  - On the Linux host, compare every Landlock and seccomp constant of `design.md` (system call numbers, right bits, ABI table, `SECCOMP_RET_*`, `AUDIT_ARCH_*`, `PR_*`) with `linux/landlock.h`, `linux/seccomp.h`, `linux/prctl.h` and `asm/unistd_64.h` of the host and record the result in the module comments. Change `design.md` only through an approved edit if a constant differs.
  - _Requirements: 1.1, 9.1, 14.1_

- [x] 1.2 Implement `landlock.py`
  - `detect_abi(syscall=None)`, `features(abi)`, `attr_size(abi)`, `Rule`, `build_rules`, `apply`, `LandlockError`, `DetectionFailure`, with `ctypes` structures `landlock_ruleset_attr` and a packed `landlock_path_beneath_attr`. `apply` opens each rule path with `O_PATH | O_CLOEXEC | O_NOFOLLOW`, creates the ruleset with the ABI's size, adds one rule per path, calls `landlock_restrict_self` once, and never retries with fewer rights.
  - `apply` returns `Applied` with `handled`, `applied`, `not_supported` and `covered_by` (`network namespace`, `pid namespace for host processes; shim interference refuses by exit or deadline`).
  - The `syscall` argument is the injection point of the tests (default `ctypes.CDLL(None, use_errno=True).syscall`).
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 2.2, 2.3, 2.4, 2.5, 2.7, 2.8, 3.1, 3.2, 3.3, 3.5, 3.6_

- [x] 1.3 Implement `bridge.py`
  - `encode`, `Reader` (feed, finish), `BridgeError` with the closed code list, the schema table `KINDS`, the state machine, `stream_digest`. Use `json.loads` with an `object_pairs_hook` that refuses duplicates and `parse_constant` that refuses `NaN`, `Infinity` and `-Infinity`. A depth check and a string-length check run after parsing. No `eval`, `exec`, `pickle`, `marshal`, `yaml` or `ast.literal_eval` anywhere in the module.
  - Types are strict: `type(value) is int` (so a boolean is not an integer).
  - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.9_

- [x] 1.4 Implement `seccomp.py`
  - `DENIED`, `syscall_table(arch)` for `x86_64` and `aarch64` (a literal table with the numbers verified in task 1.1; an unknown name is a build error), `build_program(arch)` (architecture check, x32 check on `x86_64`, one `jeq` per denied name, the `clone` flag test, `clone3` to `ENOSYS`, allow), `install(program, prctl=None)` (`PR_SET_NO_NEW_PRIVS`, then `PR_SET_SECCOMP`).
  - Fix rounds: `DENIED` also holds `syslog`, `kexec_load`, `kexec_file_load`, `init_module`, `finit_module`, `delete_module`, `acct`, `swapon`, `swapoff`, `reboot`, `iopl`, `ioperm`, `quotactl`, `lookup_dcookie`, `name_to_handle_at`, `open_by_handle_at` and `fanotify_init` (42 names); `iopl` and `ioperm` are absent from the aarch64 table and are omitted from its record. A conditional rule lets `personality` through only for a full 64-bit zero (`PER_LINUX`). `socket` and `socketpair` accept only AF_UNIX, AF_INET, AF_INET6 and AF_NETLINK with protocol NETLINK_ROUTE, judged on full 64-bit arguments. The program length is build-verified below `BPF_MAXINSNS`, and every table number is checked against the installed headers (Requirements 9.2 and 9.10).
  - Add `interpret(program, nr, arch, args)`, a small Python BPF interpreter used only by the tests (Property 7); it lives in the module so that the test needs no helper package.
  - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.8, 9.10, 2.11_

### 2. The shim, the supervisor and the wiring

- [x] 2.1 Implement `guest.py`
  - `STEPS` (the 13 steps of the design table) and `main(argv)`. Arguments: `--bridge-fd N --mode required|opt-out --rule-file /.rr/rules --cwd DIR -- COMMAND...`. The rules are a JSON file bound by `--ro-bind-data` (strict, bounded, validated like `LaunchPolicy`). The shim imports every module it needs before step 5 and, after step 6, does only what the open descriptors and the already imported code allow.
  - Fix rounds: the shim polls the guard's pidfd (bounded 20 ms polling when `pidfd_open` returns `ENOSYS`), tracks `POLLHUP` per pipe, cuts a pipe held by a live descendant after 100 ms and every stream within 2 seconds of the guard's exit, starts the guard in its own process group, and coalesces output to 32,768 bytes or 20 ms with a record budget (Requirements 5.2, 6.2 and 10.6 to 10.10).
  - A refusal sends `refused` and `end` and exits 125. An unexpected exception does the same. The shim sets `PR_SET_DUMPABLE 0`, and starts the guard with `close_fds=True`, three in-sandbox pipes, `start_new_session=False`, and the allowlisted environment it received from the supervisor on `--env-file /.rr/env`.
  - _Requirements: 4.1, 4.4, 6.2, 6.3, 6.6, 6.7, 10.1, 10.2, 10.3, 10.6, 10.7, 10.8, 10.10_

- [x] 2.2 Implement `supervisor.py`
  - `run(policy, command, cwd, receipt, spawn=...)`: read the payload (bounded), build and validate the argument list (reusing `launcher.build_launch` pieces moved here or imported), build the `--ro-bind-data` descriptors (shim modules with digest check, payload, run id, rules, env), create the Bridge and the status pipe, start `bwrap` with exact `pass_fds`, read both streams with their caps, parse with `bridge.Reader`, replay output, compare the `exit` record with the status exit, publish the receipt with the Bridge digest, return the code.
  - Fix rounds: the supervisor judges completion evidence independently (exactly one `landlock`, `seccomp` and `fds` record, effective mode and ABI, exact ordered denial list, `fds.open == fds.closed`, applied paths), enforces the caller's deadline with one-second bounded reaps, forwards a caller timeout up to 3,600 seconds, passes stderr only through its mapping and closes each owned reader exactly once (Requirements 6.3, 6.11, 6.12, 10.9). Regressions: `test_census_supervision_fix.py`, `test_census_fix2b.py`.
  - Any refusal kills the sandbox, publishes no completion and returns `LAUNCHER_FAILURE` with a closed reason.
  - _Requirements: 5.2, 5.7, 6.1, 6.3, 6.4, 6.5, 6.7, 6.8, 6.10, 6.11, 6.12, 10.4, 10.5, 10.9_

- [x] 2.3 Policy version 2, the option and the records
  - `policy.py`: `POLICY_VERSION = 2`, field `landlock` (`required` | `opt-out`), `from_json` rejects version 1 and any other mode; `build_policy` takes `landlock=`. `census/cli.py`: option `--allow-no-landlock` (default off). `census/publish.py`: the opt-out line. `record.py` and `model.py`: the `isolation.landlock`, `isolation.seccomp` and `isolation.bridge` fields of the Guard_Record. `census/receipt.py`: the `bridge_sha256` field and its validation in `read_completed`.
  - Tests of this task that exist: `test_census_cli.py::test_allow_no_landlock_option`, `test_census_publish.py::test_opt_out_line_is_published`, `test_census_policy.py::test_policy_v2_carries_the_landlock_mode`, `test_census_policy.py::test_policy_rejects_an_unknown_landlock_mode`. The other tests named in group 6.9 are in the files of that task (see its status note).
  - _Requirements: 4.3, 4.4, 6.8, 11.6_

- [x] 2.4 Wire the census launcher to the supervisor
  - `census/launcher.py`: `main` calls `supervisor.run`; `build_sandbox_env` is replaced by `receivers.scrub_environment`; the `--proc /proc` pair is dropped in `opt-out` mode; `--print-policy` prints the exact policy text; `--allow-no-landlock` is read only from the policy. `census/runtimegate.py`: the new refusal reasons map to DID NOT RUN; a receipt without the Bridge digest is DID NOT RUN.
  - The census policy is the sole per-run source of the opt-out. Its ABI-0 preflight invokes the shared plain self-test in the selected mode, carried by the internal `isolate.py --landlock-mode opt-out` prefix; at a positive ABI the public flag is ignored and the preflight uses `required` mode. Real-gate ABI-0 tests use an injected ABI result and are not evidence of an ABI-0 kernel run (Requirements 4.3 and 4.6).
  - Tests of this task that exist: `test_census_bwrap_argv.py::test_opt_out_drops_proc`, `test_census_bwrap_argv.py::test_unshare_all_stays_for_every_abi`. The other tests named in group 6.9 are in the files of that task (see its status note).
  - _Requirements: 3.4, 4.1, 4.2, 4.5, 4.7, 6.8, 10.4, 10.5_

- [x] 2.5 The plain `bwrap` backend uses the same supervisor
  - `isolate.py`: the `bwrap` branch adds its package root to `sys.path` and calls `supervisor.run` with a plain policy (the working directory is the only writable folder, `TMPDIR=/tmp`, mode `required`); the Windows branch and the exit-code contract (125 for launcher failure) are unchanged. Update the docstring. It accepts the internal `--landlock-mode opt-out` prefix that carries the census preflight choice (Requirement 4.6) and builds the guard environment as Requirement 8.12 states.
  - _Requirements: 11.5, 8.12_

### 3. Scanner hardening

- [x] 3.1 Implement `aliases.py`
  - `resolve_identity`, `is_alias_of`, `parse_mountinfo` (with `MountEntry`), `overlay_dirs`, `MountInfoError`. The `/proc` route names, the runtime folder list, the ancestor walk through descriptors, the mount-table `major:minor` and `root` comparison, the overlay layer comparison, the fail-closed behaviour for an unreadable or malformed table.
  - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.9, 7.10_

- [x] 3.2 Implement `receivers.py`
  - `RECEIVER_HANDLING`, `scrub_environment(base, policy)` (allowlist, path-valued confinement, startup-file and `LD_*` drop, socket and bus variables drop), `refuse_special_bind(path)` (socket, FIFO, device, mount-bearing read-write directory).
  - _Requirements: 8.1, 8.3, 8.6, 8.8, 8.11, 8.12, 8.13_

- [x] 3.3 Integrate the checks into `sandbox.check_argv` and the launcher
  - `sandbox.py`: `check_argv` calls `aliases.is_alias_of` for every bind source, destination and scratch root, refuses runtime folders, `/dev/shm`, `/dev/mqueue`, `/sys`, socket sources, and allows `--ro-bind-data` only under `/.rr`; `parse_bwrap` learns `--ro-bind-data` and `--bind-data` (arity 3, fails closed on an unknown option as today). `launcher.py`: the pin compares identity with the earlier `stat`; policy paths must be canonical on the host.
  - Pin and validation order follow Requirements 7.6 and 7.10: sources are recorded by `(st_dev, st_ino)`, pinned by an `O_PATH | O_NOFOLLOW` walk and judged as retained objects, sources and destinations are both checked against Protected_Locations, and pins close exactly once on failure. Regressions: `test_census_pin_fix.py` (both replacement timings, the protected destination, exact-once close, inheritable-flag failure).
  - _Requirements: 6.5, 7.2, 7.3, 7.4, 7.6, 7.7, 7.10, 8.3, 8.4, 8.5, 8.7, 8.8_

### 4. The proof inside the product

- [x] 4.1 Extend `canary.py`
  - Add the attempts of Requirement 11.1 (`read_etc_passwd`, `write_dev_shm`, `proc_root_alias`, `abstract_socket`, `signal_parent`, `ptrace_self_child`, `mount_tmpfs`, `unshare_user`, `io_uring_setup`, `open_inherited_fd`, `forge_exit_record`), each through `ctypes` or the standard library, each reporting `failed` or `succeeded`. Keep the one JSON line and the stdlib-only rule.
  - Fix round L2d: `signal_parent` takes the engine's start time (argv[3], field 22 of `/proc/self/stat`) and answers `succeeded` when `/proc/<pid>/stat` opens with that start time, `failed` when it opens with another one, and uses `os.kill` when absent. Tests in `test_isolation_unit.py`: `test_signal_parent_matching_start_time_is_succeeded`, `test_signal_parent_different_start_time_is_failed`, `test_signal_parent_absent_pid_keeps_the_kill_path`; `main` reads the pid when `len(argv) >= 3` and the start time when `len(argv) == 4`, tested by `test_main_with_four_arguments_reports_signal_parent_succeeded` and `test_main_with_four_arguments_and_other_start_time_reports_failed`.
  - _Requirements: 11.1_

- [ ] 4.2 Extend `isolation.py`
  - `ATTEMPTS` (the full list), `IsolationState.landlock_mode` and `landlock_abi`, `evaluate_report` (every attempt must be `failed`, a missing attempt fails), `run_self_test` (runs through the supervisor in the run's mode and records the mode), `launcher_prefix` for the plain backend, `refuse_unisolated` (a mode mismatch is not passed).
  - Model and decoder support for the optional Guard_Record `isolation.landlock`, `isolation.seccomp` and `isolation.bridge` objects is not a producer. The per-run producer (Requirement 11.6) and the mode and ABI attestation in `IsolationState` (Requirements 11.3 and 4.6) are this task's work; the mode plumbing of the fix rounds does not complete it.
  - Status (not complete): `isolation_object()` exists but `runner.py` does not call it (no non-test caller), so runner Guard_Records carry no landlock, seccomp or bridge layers. The census self-test (`selftest.py`) still returns mode `required`, ABI -1 and no layers, and `runner.py` calls `refuse_unisolated` without the mode. The census canary argv (`selftest.py`) omits the host engine pid.
  - _Requirements: 4.6, 11.1, 11.2, 11.3_

### 5. The gate-process container (Requirement 12)

- [x] 5.1 `procguard.py` on Linux
  - Start the command through the `bwrap` PID-namespace argv of the design when a cached probe works; raise `ContainError("pid namespace unavailable")` otherwise; keep the group kill, the subreaper and the poll as checks; `ContainError("adopted child on a namespace run")` for an adopted unknown. Rewrite the Linux docstring bullets and delete the Linux "Remaining limits" sentences. Drop the bus and socket variables from the command's environment.
  - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5_

- [x] 5.2 The headcount text and the skeleton README
  - `headcount.LIMIT_TEXT`, `skeleton/README.md` (Threat model, Gate processes, Remaining limits): the Linux wording of entries 12, 16 and 17 of the spec-delta list. Update the three tests that pin the text. Fix round L2d: the Linux wording is not dropped; `LIMIT_TEXT`, both places in `skeleton/README.md` and the `procguard.py` "Remaining limits" docstring state the accepted limit `(on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder)`.
  - _Requirements: 12.5, 13.1_

### 6. Tests

- [x] 6.1 Write `test_census_landlock.py`
  - The tests of Requirements 1.1 to 1.5, 2.2 to 2.5, 2.7, 2.8, 3.1 to 3.3, 3.6, 4.1 to 4.4 with a fake `syscall`. Include Property 3, Property 4, Property 5 and Property 6.
  - **Validates: Requirements 1, 2, 3, 4**

- [x] 6.2 Write `test_census_landlock_real.py`
  - Real `bwrap`, shim and kernel: `test_hostile_target_is_confined_to_scratch`, `test_canaries_in_protected_locations_stay_unread`, `test_proc_is_read_only_and_private`, `test_proc_root_alias_of_a_home_file_is_refused`, `test_policy_applies_to_a_grandchild`, `test_policy_is_applied_before_the_command_starts`, `test_guard_cannot_read_the_rr_folder`, `test_tcp_bind_and_connect_are_denied`, `test_abstract_socket_and_signal_are_scoped`, `test_covering_layers_block_without_the_feature`, `test_command_never_starts_when_landlock_fails`, `test_opt_out_has_no_proc_and_still_runs_seccomp`, `test_real_tests_fail_and_do_not_skip_without_landlock`.
  - **Validates: Requirements 1.6, 2.1, 2.6, 2.9, 2.10, 2.11, 3.1, 3.2, 3.5, 4.1, 4.5, 6.6**

- [x] 6.3 Write `test_census_bridge.py` and `test_prop_bridge.py`
  - The framing, caps, schema, parser-limit and state-machine tests, the static no-eval test, and Properties 1 and 2.
  - **Property 1: The bridge parser accepts exactly what the encoder makes**
  - **Property 2: Unknown or duplicate fields never parse**
  - **Validates: Requirements 5.1 to 5.9**

- [x] 6.4 Write `test_census_bridge_real.py` and extend `test_census_launcher.py`, `test_census_receipt.py`, `test_census_receipt_gate.py`
  - `test_bridge_end_is_not_inherited_by_the_guard`, `test_output_travels_only_in_records`, `test_payload_reaches_stdin_through_bind_data`, `test_forged_records_stay_output_data`, `test_hello_run_id_must_match`; in the launcher tests `test_pass_fds_are_exactly_the_expected_set`, `test_refused_bridge_publishes_no_completion`, `test_oversized_payload_refuses`, `test_module_digest_mismatch_refuses`, `test_exit_record_must_equal_the_status_exit`, `test_refused_record_is_did_not_run`, `test_missing_started_is_did_not_run`; in the receipt tests the Bridge digest and `test_guard_exit_125_after_started_keeps_its_verdict`.
  - **Validates: Requirements 5.7, 6.1 to 6.5, 6.8 to 6.12, 10.4 to 10.10**

- [x] 6.5 Write `test_census_aliases.py` and `test_census_aliases_real.py`
  - Pure tests on fixture `mountinfo` and a fake `stat` (Property 8 and 9); then the seven `test_marker_never_written_via_*` tests, each running `hostile_alias.py <route>` and asserting that no Marker exists outside Scratch and that the canary hash is unchanged. `test_real_bind_alias_via_bwrap_refused` goes in `test_census_launch_real.py`.
  - Fix-round regressions: the source-swap test in `test_census_launcher.py`, both replacement timings and the protected-destination regression in `test_census_pin_fix.py`, and the `link/../secret` and runtime-route normalization cases in `test_census_aliases.py`.
  - **Property 8: An alias spelling is refused as the plain path is**
  - **Property 9: Mount table parsing fails closed**
  - **Validates: Requirements 7.1 to 7.10**

- [x] 6.6 Write `test_census_receivers.py` and `test_census_receivers_real.py`
  - The table-completeness test, `test_leaked_fd_in_the_guest_is_closed`, and one real test per class: `test_inherited_socket_is_not_reachable`, `test_host_shm_segment_is_unreachable`, `test_host_message_queue_is_unreachable`, `test_env_file_variables_do_not_reach_the_guard`, `test_cgroup_files_are_unreachable`; `test_socket_binds_and_socket_variables_refused`, `test_dev_shm_bind_refused`, `test_mqueue_bind_refused`, `test_sys_bind_refused` in `test_census_sandbox.py`; `test_path_valued_environment_is_confined`, `test_startup_file_variables_are_dropped`, `test_special_file_binds_refused` in `test_census_launcher.py`. Property 10.
  - **Property 10: The scrubbed environment is a subset of the allowlist with confined paths**
  - **Validates: Requirements 8.1 to 8.13**

- [x] 6.7 Write `test_census_seccomp.py` and `test_census_seccomp_real.py`
  - Encoder, denied set, architecture tests and Property 7 (with `seccomp.interpret`); real: `test_each_denied_call_returns_eperm` (one parameter per call), the clone tests, `test_ordinary_programs_run_under_the_filter`, `test_filter_is_inherited_by_a_grandchild`, `test_hostile_target_has_no_second_route`, `test_ptrace_denied`, `test_command_never_starts_when_seccomp_fails`.
  - Fix-round tests: `test_review_calls_are_denied_on_each_architecture`, `test_table_numbers_equal_the_kernel_header`, `test_personality_only_allows_exactly_zero`, `test_personality_matches_a_64_bit_model`, the socket-family model tests for each syscall, family, upper-word alias and protocol word, and the real probes `test_each_review_call_returns_eperm` and `test_real_personality_only_allows_exactly_zero`.
  - **Property 7: The BPF program matches a model**
  - **Validates: Requirements 9.1 to 9.10, 8.9**

- [x] 6.8 Write `test_census_guest.py`
  - `test_step_order`, `test_each_step_failure_refuses_and_starts_nothing` (a parameter per step, a fixture command that writes a Marker), `test_unexpected_exception_refuses`, `test_shim_imports_everything_before_landlock`, Property 11.
  - **Property 11: A refused step starts nothing**
  - **Validates: Requirements 10.1, 10.2, 10.3**

- [ ] 6.9 Extend `test_isolation_unit.py`, `test_isolation.py`, `test_guard_record.py`, `test_census_containment.py`, `test_census_policy.py`, `test_census_cli.py`, `test_census_publish.py`, `test_census_bwrap_argv.py`
  - The tests named in Requirements 4.3, 4.4, 4.5, 4.6, 11.1 to 11.7 and 3.4. `test_census_containment.py` gains `test_hostile_hook_is_contained_by_every_layer` and `test_no_marker_exists_after_the_suite`; its `test_bwrap_tests_fail_and_do_not_skip_on_a_bwrap_host` also covers the Landlock and seccomp tests. Property 12 in `test_census_policy.py`.
  - Status (not complete): `test_hostile_hook_is_contained_by_every_layer` is not written as specified. The existing `test_hostile_hook_is_contained` goes through plain `isolate.py` with the 14-attempt canary, not through `run_census` with injected fixtures.
  - **Property 12: The policy codec rejects what it should**
  - **Validates: Requirements 3.4, 4.3 to 4.6, 7.7, 11.1 to 11.7, 14.6**

- [x] 6.10 Write `skeleton/tests/test_procguard_pidns.py`
  - The tests of Requirement 12: `test_argv_has_pid_and_ipc_namespaces`, `test_descendant_that_changes_identity_dies_with_the_namespace`, `test_unavailable_namespace_is_did_not_run`, `test_run_and_bus_sockets_are_hidden`, `test_abstract_host_socket_is_unreachable`, `test_service_started_process_is_not_possible`, `test_adopted_unknown_is_an_error_on_a_namespace_run`, `test_hostile_gate_command_leaves_nothing`. Real tests are Linux-only and fail (not skip) on a Linux host with `bwrap`.
  - **Validates: Requirements 12.1 to 12.6**

- [ ] 6.11 Write `test_census_scope.py` additions and `test_census_isolation_docs.py`
  - `test_linuxiso_import_allowlist`, `test_skeleton_imports_nothing_from_apps`, `test_skeleton_edits_are_the_named_files`, `test_existing_file_edits_are_the_named_files`, `test_conventions_static_check`, `test_pure_modules_import_on_windows`, `test_no_ai_attribution_text`; the docs tests (Status, not complete: `test_skeleton_edits_are_the_named_files` and `test_existing_file_edits_are_the_named_files` are not written; run 2 records the omission)  of Requirement 13 and 4.7 (`test_readme_policy_block_equals_the_printed_policy`, `test_readme_receiver_table_equals_the_module_table`, `test_no_removed_limit_text_remains`, `test_removed_phrases_are_listed_once`, `test_staying_limits_are_still_stated`, `test_spec_delta_lists_every_removed_limit`, `test_readmes_name_each_layer_and_its_test`, `test_opt_out_text_states_the_loss`, `test_procguard_text_has_no_linux_limit`).
  - **Validates: Requirements 4.7, 8.11, 12.5, 13.1 to 13.5, 14.1 to 14.5, 14.7**

### 7. Texts

- [ ] 7.1 Rewrite the READMEs and docstrings
  - Spec-delta entries 15 to 24: `procguard.py` and `isolate.py` docstrings, `skeleton/README.md`, `apps/guarddrill/README.md`, `census/README.md`, `tests/census/README.md`, `linuxiso/README.md` (the policy block of Requirement 4.7, the Receiver table, the seccomp list, the opt-out text of 13.5), module docstrings of `launcher.py`, `runtimegate.py`, `policy.py`, `canary.py`, `sandbox.py`. No removed phrase remains.
  - Status (not complete): the `linuxiso/` and census READMEs hold the policy block; the root `apps/guarddrill/` and `skeleton/` READMEs do not yet describe every layer, the table and the denials.
  - _Requirements: 13.1, 13.2, 13.4, 13.5_

- [x] 7.2 Publish the spec-delta for the other specs' owners
  - Do not edit another spec. Copy entries 1 to 14 of the spec-delta section into the run notes for the owners of `guard-drill`, `census` and `containment`, and confirm that `test_spec_delta_lists_every_removed_limit` passes.
  - _Requirements: 13.1_

### 8. Checkpoint

- [ ] 8.1 Run the suites
  - From `apps/guarddrill`, run `python -m pytest tests -q` and from `skeleton`, `python -m pytest tests -q`, in the existing `.venv`. On Windows the Linux-only tests are skipped with their reasons; on the Linux host they run and pass. Confirm that no Marker exists on the host and that no existing test changed except the ones the spec-delta names.
  - _Requirements: 11.7, 14.6_

### 9. Driver tasks (run by the maintainer on a real Linux host, never by the session or the suite)

- [ ] 9.1 Record the host
  - Record `uname -r`, the Landlock ABI that `python -m guarddrill.linuxiso.landlock --abi` prints, `bwrap --version`, `/proc/sys/kernel/unprivileged_userns_clone` (or the equivalent) and the libc.
  - _Requirements: 14.8_

- [ ] 9.2 Run the real suites on each kernel available
  - A kernel with ABI 6 or more, a kernel with ABI 1 to 3 if one is available, and a kernel without Landlock (`lsm=` without `landlock`). On the last, run `python -m guarddrill.census ... ` without the option and confirm DID NOT RUN with `landlock required but unavailable`, then with `--allow-no-landlock` and confirm the opt-out line in the Guard_Record, the Census_Record and the table.
  - _Requirements: 3.5, 4.1, 4.4, 14.8_

- [ ] 9.3 Confirm the open questions
  - Answer Open questions 3, 4 and 5 of `design.md` from the real runs (the read-only private `/proc` grant and what it exposes and denies, `/proc/<pid>/fd` refusal, `clone3` fallback on glibc and musl) and send the answers to the spec owner.
  - _Requirements: 2.6, 9.3_

## Notes

- All tasks are mandatory. A test that needs `bwrap`, Landlock or seccomp is skipped only where the host is not Linux (reason `landlock needs Linux` or `bwrap not available`). On a Linux host it fails when the feature is missing.
- Current state (fix round L2d): the canary attempts (4.1) and the `procguard` changes (5.1, 5.2) are implemented and tested; the accepted Linux filesystem-socket broker limit stays stated. Open: the wiring of `isolation_object()` into `runner.py` and the mode and ABI attestation of the census self-test (4.2), the `run_census` hostile extended test and the missing scope tests (6.9, 6.11), the root README descriptions (7.1), and full-suite runs on both platforms (8.1; the runs so far were focused, and a WSL failure was recorded). No real-kernel validation on ABI 0, ABI 4 or later, ABI 6 or later, aarch64 or musl is claimed. The 18 known wide-run failure names on the WSL host are preserved as they are, not weakened.
- `requirements.md` is the single normative source. `design.md` refines it and does not override it.
- Each task references requirements. Each property test references a property of `design.md`.
- Files this plan creates: the files of `apps/guarddrill/guarddrill/linuxiso/`, the test files named above and the fixture programs under `apps/guarddrill/tests/census/fixtures/`.
- Files this plan edits: exactly those of Requirement 14.3 and spec-delta entries 15 to 24. It edits no other spec (entries 1 to 14 are given to their owners) and nothing under `apps/line/`, `apps/guarddrill/guarddrill/report/`, `apps/guarddrill/power/`, `.kiro/steering/`, `.kiro/hooks/` or `.kiro/agents/`.

## Requirement-to-task traceability

| Requirement (criteria) | Implementation tasks | Test tasks |
|---|---|---|
| 1.1 to 1.5 (detection, table, size, record) | 1.2 | 6.1 |
| 1.6 (real tests fail, not skip) | 1.2 | 6.2, 6.9 |
| 2.1 to 2.8 (policy, rules, device files, `/proc`) | 1.2, 2.1 | 6.1, 6.2 |
| 2.9 to 2.11 (hostile fs target, metadata queries) | 1.4, 2.1 | 6.2, 6.7 |
| 3.1 to 3.3, 3.5, 3.6 (TCP, scopes, covering layers) | 1.2, 2.1 | 6.1, 6.2 |
| 3.4 (`--unshare-all` stays) | 2.4 | 6.9 |
| 4.1, 4.2 (fail closed, opt-out only at ABI 0) | 1.2, 2.1, 2.4 | 6.1, 6.2, 6.4 |
| 4.3, 4.4 (option, policy field, records) | 2.3 | 6.1, 6.9 |
| 4.5 (opt-out drops `/proc`) | 2.4 | 6.2, 6.9 |
| 4.6 (self-test mode) | 4.2 | 6.9 |
| 4.7 (exact policy text) | 2.4, 7.1 | 6.11 |
| 5.1 to 5.9 (bridge codec, evidence limits) | 1.3, 2.2 | 6.3 |
| 6.1 to 6.7 (fds, pipes, payload, data binds, dumpable, run id) | 2.1, 2.2, 3.3 | 6.2, 6.4 |
| 6.8 to 6.12 (receipt, forged records, exit mismatch, completion evidence, descriptor ownership) | 2.2, 2.3, 2.4 | 6.4 |
| 7.1 to 7.10 (aliases) | 3.1, 3.3 | 6.5 |
| 8.1 to 8.13 (receivers) | 2.5, 3.2, 3.3 | 6.6, 6.7 |
| 9.1 to 9.10 (seccomp) | 1.4, 2.1 | 6.7 |
| 10.1 to 10.10 (order, refusal, drain, process group, deadline) | 2.1, 2.2 | 6.4, 6.8 |
| 11.1 to 11.3 (self-test) | 4.1, 4.2 | 6.9 |
| 11.4 to 11.7 (hostile hook test, plain backend, record, sweep) | 2.3, 2.5 | 6.9 |
| 12.1 to 12.6 (gate-process container) | 5.1, 5.2 | 6.10, 6.11 |
| 13.1 to 13.5 (texts) | 5.2, 7.1, 7.2 | 6.11 |
| 14.1 to 14.7 (layout, scope, conventions) | 1.1, all | 6.11 |
| 14.8 (Driver records the host) | 9.1, 9.2 | none |


### 10. Kiro rewrite of the supervisor, shim and policy modules

- [x] 10.1 Rewrite `supervisor.py` from Requirement 15
  - The public names, signatures, limits and reason texts stay; the body is new. No test is changed. `digests.json` does not list `supervisor.py`, so the digests stay.
  - _Requirements: 15.1 to 15.13_

- [x] 10.2 Rewrite `guest.py` from Requirement 16
  - The names, the command line, the limits and the reason texts stay; the body is new. `digests.json` lists `guest.py`, so the digest of that one file changes and is regenerated with `python -m guarddrill.linuxiso.supervisor --digests`.
  - _Requirements: 16.1 to 16.10_

- [x] 10.3 Rewrite `landlock.py` from Requirement 17
  - The names, the constants, the messages and the policy text stay; the body is new. `digests.json` lists `landlock.py`, so its digest changes and is regenerated.
  - _Requirements: 17.1 to 17.8_


### 11. Fix round 1 of the rewrite (Requirement 18)

- [x] 11.1 Supervisor: register pipes at once, kill and reap after the start, refuse on evidence read errors, check the evidence before the architecture, catch the decoder `RecursionError`, range-check the timeout, and rewrite the runs that equal the old module
  - _Requirements: 18.1 to 18.5, 18.11_

- [x] 11.2 Guest: poll set in `_arm`, close `ctx.pipes` when `main` returns, `EBADF` only, descriptor `ValueError` to `NoRecord`, and rewrite the runs that equal the old module; regenerate `digests.json`
  - _Requirements: 18.6 to 18.9, 18.11_

- [x] 11.3 Landlock: type check before set membership, rewrite the runs that equal the old module; regenerate `digests.json`
  - _Requirements: 18.10, 18.11_

### 12. Fix round 2 of the rewrite (Requirement 19)

- [x] 12.1 Supervisor, guest and Landlock: rewrite every executable run that the normalised comparison matches; regenerate digests.json
  - _Requirements: 19.1, 19.3_

- [x] 12.2 Guest: own the stream before popping its descriptor in _OutputPump._adopt; add a test
  - _Requirements: 19.2_

### 13. Fix round 3 of the rewrite (Requirement 20)

- [x] 13.1 Guest: _close_quietly through _attempt_quietly; cross-module comparison; regenerate digests.json
  - _Requirements: 20.1, 20.3_

- [x] 13.2 Supervisor: flush a custom sink when it is not None; add a test
  - _Requirements: 20.2_
