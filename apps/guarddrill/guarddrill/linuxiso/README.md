# linuxiso

The Linux isolation layers of the Guard Drill sandbox. Standard library only (`ctypes` reaches
Landlock and seccomp). A guard command runs inside `bwrap` as before, and the shim that `bwrap`
starts first adds the layers below before it starts the command.

| File | Runs | What it is |
|---|---|---|
| `landlock.py` | inside the sandbox, in tests | ABI detection, the feature table, the rules, the one `apply` |
| `seccomp.py` | inside the sandbox, in tests | the classic BPF filter, `install`, and `interpret` (a model used by tests) |
| `bridge.py` | both sides | length-prefixed JSON records, the strict parser and its state machine |
| `guest.py` | inside the sandbox | the shim: thirteen steps, refusal at the first failure |
| `aliases.py` | outside | does a path reach a Protected_Location by another route |
| `receivers.py` | outside | the handling table of the write receivers, the environment scrubber |
| `supervisor.py` | outside | starts `bwrap`, reads the Bridge and the status stream, replays output, publishes the receipt |
| `digests.json` | data | SHA-256 of `landlock.py`, `seccomp.py`, `bridge.py` and `guest.py` |

`guest.py`, `landlock.py`, `seccomp.py` and `bridge.py` are bound into the sandbox with
`--ro-bind-data`, so they import nothing from `guarddrill` or `redrabbit`. Regenerate
`digests.json` after any edit of those four files:
`python -m guarddrill.linuxiso.supervisor --digests`.

The digest comparison is a consistency check between the modules and `digests.json` in the
same trusted directory. It detects a stale or mismatched bundle; replacing both a module
and its digest is trusted code replacement and passes this check. It does not authenticate
the bundle against changes by someone who controls that directory.

## Output and supervision

The shim waits on the guard's pidfd alongside its input and output pipes (with 20 ms polling
when `pidfd_open` returns `ENOSYS`). Once the guard exits, a pipe with no writer left
(`POLLHUP`) is drained to EOF; a pipe still held by a live descendant is read for at most
100 ms more, then cut and marked `truncated`. Every stream, including one whose writer is
reopened after the hang-up, is cut and marked `truncated` 2 s after the guard exits at the
latest. The shim then sends the guard's exit and ends.
A detached child holding a pipe open cannot hold the verdict open; the PID namespace removes
remaining children when its init exits. Output is gathered until 32 KiB or a 20 ms timer. Each stream
has a 1 MiB byte cap and at most 4,096 output records, including a reserved truncation
record. Excess output is drained and marked `truncated`; it does not refuse a run. The
bridge byte cap accounts for base64 expansion, bounded record overhead and control records.
Tests: `test_census_supervision_fix.py::test_detached_child_holding_stdout_does_not_hide_parent_exit`,
`::test_120000_one_byte_writes_are_coalesced_without_bridge_refusal`,
`test_census_fix2_supervision.py::test_finite_queued_output_drains_to_eof_after_slow_reads`,
`::test_live_descendant_output_cutoff_is_reported_as_truncated`.

The supervisor deadline is the caller's timeout (`--timeout`, at most 3,600 s, forwarded by
the runner and the receipt gate), else 3,600 s; kill and reap waits are bounded. The PID
namespace isolates host processes. The guard starts in its own process group, so the usual
`kill 0` / `killpg(0, ...)` cleanup reaches only the guard's own group, never the shim.
The shim and guard still share the namespace and the same Landlock domain, so neither that
namespace nor the ABI 6 SIGNAL scope protects the shim from a guard that signals it by PID.
A signalled shim produces no accepted completion; a stopped shim reaches the deadline and
refuses. Tests: `test_census_supervision_fix.py::test_stopped_or_signalled_shim_is_a_bounded_refusal`,
`test_census_fix2_supervision.py::test_group_cleanup_cannot_signal_the_shim`.

The seccomp filter allows `socket` and `socketpair` only for `AF_UNIX`, `AF_INET`, `AF_INET6`,
and `AF_NETLINK` with protocol `NETLINK_ROUTE` (glibc `getifaddrs` needs it), checking all
64 bits of each argument. Every other family returns `EPERM`, including `AF_VSOCK`, which a
network namespace and Landlock do not isolate. `io_uring` is denied, so its socket
operation cannot bypass the rule. Tests: `test_census_seccomp.py`,
`test_census_seccomp_real.py::test_census_vsock_host_connection_is_blocked_before_connect`.

The plain backend (`isolate.py`) sets `HOME` and `TMPDIR` to the sandbox's `/tmp`, keeps
`PATH` entries that lie under the bound system folders, the Python prefixes or the working
folder (falling back to `/usr/bin:/bin`), passes an allowlist of bounded ambient settings
(`USER`, `LOGNAME`, `SHELL`, `LANG`, `LC_*`, `TERM` and the git safety variables), the
Engine's disabled git credential helper, and only the synthetic credential variables named
with `--credential-env`. Other host variables do not reach the guard. Tests:
`test_census_receiver_review_fix.py`, `test_census_fix2b.py`.

Before `started`, the bridge requires exactly one `landlock`, one `seccomp` and one `fds`
record. The supervisor checks the effective policy mode, a positive ABI in required mode
and the exact seccomp denial list. An opt-out request on a kernel with Landlock still has
effective mode `required`. Payload read errors refuse with `payload unreadable`.
Tests: `test_census_supervision_fix.py` and `test_census_receipt_gate.py`.

## Resolved paths and metadata

Landlock judges the resolved object, rather than the spelling used to reach it. A route
such as `/proc/self/root/usr/bin/env`, `/proc/thread-self/root/...` or `/dev/fd/0` can work
when its target is already allowed or is a guard pipe. `readlink /proc/self/exe` may work
too. A fresh `--proc /proc` with `--unshare-all` and `--cap-drop ALL` gets `READ_FILE` and `READ_DIR` only,
so the interpreter integrity probe can read `/proc/self/maps`. Its process entries belong
to the private PID namespace; host processes are not visible. No write or execute right is
granted on proc objects. PID 1 and the shim's cmdline and status are readable; these expose
host bind and home paths and the guard command. `/proc/self/mountinfo` is readable, including
bind source roots and the `/etc/localtime` target. Non-process files `/proc/cmdline` and
`/proc/sys/*` reads are also readable. PID 1's environ, maps, mem and fd/root/cwd targets are
denied by Landlock ptrace scoping. The shim's are denied by non-dumpable plus no capabilities
(descriptor names can be listed). A route to a protected file still has no grant on the
resolved object.

`stat()` and `inotify_add_watch()` can succeed on visible objects whose file contents are
unreadable. Landlock does not mediate these metadata queries or watch registration, and
they do not grant reads of file contents or writes. Read-only mounts still constrain writes.
The filter denies `fanotify_init`; `personality` is allowed only with `PER_LINUX` (zero).
Tests: `test_census_review_docs.py` and `test_census_seccomp_real.py`.

## The layers and the test that proves each

| Layer | Test |
|---|---|
| Landlock detection, feature table, attribute size | `test_census_landlock.py` |
| Landlock policy (read, write, device rules, read-only private `/proc`, no `/.rr`) | `test_census_landlock.py`, `test_census_landlock_real.py::test_hostile_target_is_confined_to_scratch`, `::test_proc_is_read_only_and_private` |
| TCP and scope rules, covering layers | `test_census_landlock_real.py::test_tcp_bind_and_connect_are_denied`, `::test_abstract_socket_and_signal_are_scoped`, `::test_covering_layers_block_without_the_feature` |
| Fail closed, one opt-out | `test_census_landlock.py::test_required_landlock_unavailable_refuses`, `::test_opt_out_is_honoured_only_without_landlock`, `test_census_landlock_real.py::test_command_never_starts_when_landlock_fails` |
| Bridge codec, caps, schema, order | `test_census_bridge.py`, `test_prop_bridge.py` |
| Bridge is the only way out (descriptors, pipes, payload, forged records) | `test_census_bridge_real.py`, `test_census_launcher.py` |
| Alias scanner | `test_census_aliases.py`, `test_census_aliases_real.py` |
| Receiver handling | `test_census_receivers.py`, `test_census_receivers_real.py` |
| seccomp filter | `test_census_seccomp.py`, `test_census_seccomp_real.py` |
| Shim steps and refusal | `test_census_guest.py` |

## Verified constants

Each Landlock and seccomp constant was compared with the kernel headers of the host
(`linux/landlock.h`, `linux/seccomp.h`, `linux/audit.h`, `linux/prctl.h`, `linux/sched.h`,
`linux/bpf_common.h`, `asm/unistd.h`, `asm/unistd_64.h`, `asm-generic/unistd.h`). The header
lines are in the module comments of `landlock.py` and `seccomp.py`. The values that the header
of that host does not carry (`LANDLOCK_ACCESS_FS_IOCTL_DEV`, the two `LANDLOCK_SCOPE_*` bits and
the 24-byte ruleset attribute) are marked unverified there. A wrong value is refused by the
kernel (`EINVAL`), which refuses the launch.

## Landlock policy (exact)

```
Landlock policy of the census sandbox
mode: required (the default). A launch on a kernel without Landlock is DID NOT RUN with the reason `landlock required but unavailable`.
opt-out: --allow-no-landlock, honoured only when the kernel has no Landlock (ABI 0). It is recorded in the Guard_Record, the Census_Record and the published table. On a kernel with Landlock the option is ignored and the layer is applied.
handled file system rights: every right of the detected ABI (ABI 1: EXECUTE, WRITE_FILE, READ_FILE, READ_DIR, REMOVE_DIR, REMOVE_FILE, MAKE_CHAR, MAKE_DIR, MAKE_REG, MAKE_SOCK, MAKE_FIFO, MAKE_BLOCK, MAKE_SYM; ABI 2 adds REFER; ABI 3 adds TRUNCATE; ABI 5 adds IOCTL_DEV). A right with no rule is denied.
read rules (EXECUTE, READ_FILE, READ_DIR): each read-only bind of the sandbox: /usr, /bin, /sbin, /lib, /lib64 (where present), the /etc entries ld.so.cache, ld.so.conf, ld.so.conf.d, alternatives and localtime, and the interpreter prefixes sys.prefix and sys.base_prefix. A fresh --proc /proc with --unshare-all and --cap-drop ALL also gets READ_FILE and READ_DIR only; its process entries belong to the private PID namespace. PID 1 and shim cmdline/status are readable, exposing host bind and home paths and the guard command. /proc/self/mountinfo is readable, including bind source roots and the /etc/localtime target; /proc/cmdline and /proc/sys/* reads are also readable. PID 1's environ, maps, mem and fd/root/cwd targets are denied by Landlock ptrace scoping; the shim's are denied by non-dumpable plus no capabilities.
write rules (every handled right except MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV): the run's working folder and the private /tmp. Nothing else is writable.
device files, one rule per file and none on /dev: /dev/null READ_FILE, WRITE_FILE and TRUNCATE; /dev/zero, /dev/urandom and /dev/random READ_FILE.
no right on /sys, /run, /dev/shm, /dev/mqueue, /dev/tty, /.rr, the home folder or any other path. MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV are never granted.
TCP (ABI 4 and later): NET_BIND_TCP and NET_CONNECT_TCP are handled and no port rule is added, so every TCP bind and connect is denied.
scopes (ABI 6 and later): ABSTRACT_UNIX_SOCKET and SIGNAL are handled, so the command cannot reach an abstract socket or signal a process outside its domain.
below ABI 4 and ABI 6 the missing feature is recorded as not_supported with the layer that still covers it: the network namespace for TCP and abstract sockets, the pid namespace for host signals. The shim shares the command's namespace and domain; a signalled shim or a shim stopped past the supervisor deadline refuses the run.
```

Test: `test_census_isolation_docs.py::test_readme_policy_block_equals_the_printed_policy`
(the census README holds the same block word for word).

## The opt-out

`--allow-no-landlock` exists for a kernel without Landlock only (ABI 0). On a kernel with
Landlock it is ignored and the layer is applied. An opt-out run is recorded in the
Guard_Record, the Census_Record and the published table, as `landlock: not applied (opt-out,
kernel without landlock)`. An opt-out run is not fully isolated: the file-system, TCP and
scope rules of Landlock are not enforced, only the namespaces (`--unshare-all`) and the
seccomp filter. What is lost is the Landlock read, write, device, TCP and scope policy.
Test: `test_census_isolation_docs.py::test_opt_out_text_states_the_loss`.

## The Receiver table

Every write receiver has one handling and one test. The table is `receivers.RECEIVER_HANDLING`
word for word (`test_census_isolation_docs.py::test_readme_receiver_table_equals_the_module_table`).

| Receiver class | Handling |
|---|---|
| open descriptors passed in | closed: pass_fds is exact, the shim closes all but the Bridge, the guard starts with close_fds |
| inherited sockets | refused or unreachable: no socket is passed, socket and bus variables are dropped, a socket bind is refused, abstract sockets live in the network namespace and are scoped by Landlock from ABI 6 |
| shared memory and /dev/shm | unreachable: own IPC namespace, own /dev/shm, no host bind, no Landlock rule |
| message queues | unreachable: own IPC namespace, no mqueue mount, a bind of /dev/mqueue is refused |
| environment files | refused: the environment is rebuilt from an allowlist, path values are confined to Scratch or /dev/null, startup-file variables are dropped |
| cgroup files | unreachable: no /sys, own cgroup namespace, no Landlock rule, a bind under /sys is refused |
| special-file binds | refused: only directories and regular files can be bound, a read-write directory that holds another mount is refused |
| other processes | refused or unreachable: host processes isolated by the PID namespace; ptrace and process_vm_* denied by seccomp. The shim shares the guard's PID namespace and Landlock domain; a signalled shim or a shim stopped past the supervisor deadline is a refusal |

## The seccomp denial list

The filter denies these 42 calls with `EPERM` (`iopl` and `ioperm` are absent from the
aarch64 and generic table and are omitted there), returns `ENOSYS` for `clone3`, denies
`clone` with a namespace flag, kills a foreign architecture, allows `personality` only for
`PER_LINUX` (zero), and allows `socket`/`socketpair` only for the families named above
(`test_census_seccomp.py`, `test_census_seccomp_real.py`):

```
ptrace, process_vm_writev, process_vm_readv, keyctl, add_key, request_key, bpf,
perf_event_open, userfaultfd, mount, umount2, unshare, setns, pivot_root, chroot,
io_uring_setup, io_uring_enter, io_uring_register, fsopen, fsconfig, fsmount, fspick,
move_mount, open_tree, mount_setattr, syslog, kexec_load, kexec_file_load, init_module,
finit_module, delete_module, acct, swapon, swapoff, reboot, iopl, ioperm, quotactl,
lookup_dcookie, name_to_handle_at, open_by_handle_at, fanotify_init
```
