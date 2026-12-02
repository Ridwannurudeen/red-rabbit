# Design Document

## Overview

Linux isolation today is one layer: `bwrap --unshare-all` with read-only system binds, one writable folder and a private `/tmp`. The census launcher (`guarddrill.census.launcher`) validates the bind list against a frozen `LaunchPolicy`, pins every bind by file descriptor, rebuilds the environment from an allowlist, supervises `bwrap` through `--json-status-fd` and publishes a receipt. That keeps the sandbox from being mis-built. It does nothing once the guard command runs: any path that `bwrap` leaves visible can be read, any system call is allowed, and the guard inherits the host's standard descriptors.

This design adds four layers and one extension, all inside or around that sandbox, using `ctypes` and the standard library only:

1. A **Guest_Shim** that `bwrap` starts first. It closes descriptors, sets `no_new_privs`, applies **Landlock**, installs a **seccomp** filter, and then starts the guard command with pipes of its own.
2. A **Bridge**: one pipe from the shim to the supervisor, carrying length-prefixed JSON records with a fixed schema. Output, payload and receipt evidence cross the boundary only as data.
3. **Scanner hardening** in `sandbox.check_argv` and the launcher: Alias resolution by identity and mount table, and one handling per Receiver class.
4. **procguard on Linux** (Requirement 12): the gate command runs in a PID namespace, so a descendant cannot outlive it. This closes the identity-change and adoption limits that `procguard.py` stated, and the service and bus routes under `/run`; it does not close brokers reached through other filesystem sockets (an accepted limit, see section 12 of the spec-delta). It exceeds the five items of the brief and is flagged in Open questions.

The result: every Linux limit that the repository states (requirements.md, Background, L1 to L9) is either enforced by the kernel and tested with hostile code, is a statement of the exact policy, or (L8, filesystem-socket brokers) is an accepted limit that stays stated, and the texts that listed them are rewritten (spec-delta section).

### Design decisions

| # | Decision | Reason |
|---|---|---|
| 1 | A guest shim inside `bwrap`, not a policy applied by the supervisor. | Landlock and seccomp restrict the calling thread and its descendants. The supervisor lives outside the sandbox and needs its own freedom. `bwrap` must first make the mounts, which needs `mount` and `unshare`, which seccomp then denies. |
| 2 | Modules enter the sandbox by `--ro-bind-data`, not by a path bind. | A path bind of the Red Rabbit checkout is a Protected_Location and `check_argv` refuses it. A data bind needs no host path and no pinned directory descriptor. The supervisor checks each module's SHA-256 first. That comparison is a consistency check between the four module files and `digests.json` in the same trusted directory; it catches mismatched bundles. Replacing a module together with its matching digest is trusted code replacement and passes the check, so the digest file is not an independent authenticity or integrity trust root. |
| 3 | Landlock is judged on the real object, so `/proc` is simply not granted. | Landlock judges the resolved object and the access requested, not the path spelling. Rules attach to inodes of file hierarchies, so `/proc/self/root/home/x` resolves to the real `/home/x` and is judged there. The one proc rule is a `READ_FILE`/`READ_DIR` grant on a fresh private `/proc` (only under `--proc /proc`, `--unshare-all` and `--cap-drop ALL`, see Requirement 2.6); environment, maps, memory and descriptor targets of PID 1 and the shim stay denied, so those need no alias list at run time. A route through proc or an fd link to an object that already has a grant, or to an available guard pipe, can still succeed; a route to an ungranted protected file stays denied. The alias scanner (Requirement 7) covers the bind list before launch, where Landlock is not yet in effect. |
| 4 | Higher ABI features are applied when present and recorded when absent. | The rights of ABI 4 and 6 are depth over `--unshare-all`. Refusing on their absence would refuse safe kernels. The record names the covering layer. |
| 5 | One opt-out, honoured only at ABI 0, recorded in four places. | A flag that also worked at ABI 1 or more would let a user turn a working layer off. |
| 6 | The terminal verdict stays the `bwrap` status exit code. Bridge records are evidence. | A forged record cannot change a verdict. The run key and Landlock keep the guard from reading the key; the status stream makes the forgery harmless where they do not. |
| 7 | `clone3` answers `ENOSYS`. | glibc retries with `clone` on `ENOSYS` only. Namespace flags are filterable on `clone`, not on `clone3` (the flags sit in a struct the BPF program cannot read). |
| 8 | The gate command is not put under the file system policy. | Gate `pytest` must write the worktree and the common git directory. The PID namespace (liveness) and the existing before-and-after file check (writes) are its controls. Stated as a decision, not a limit. |

### Research summary

- Landlock (Linux 5.13 and later). ABI 1 (5.13): 13 file system rights. ABI 2 (5.19): `REFER`. ABI 3 (6.2): `TRUNCATE`. ABI 4 (6.7): `NET_BIND_TCP`, `NET_CONNECT_TCP`. ABI 5 (6.10): `IOCTL_DEV`. ABI 6 (6.12): scopes `ABSTRACT_UNIX_SOCKET` and `SIGNAL`. The system call numbers 444, 445 and 446 are the same on every architecture. `landlock_ruleset_attr` is `{u64 handled_access_fs; u64 handled_access_net; u64 scoped;}` and the kernel accepts a shorter struct when the size is passed. `landlock_path_beneath_attr` is packed `{u64 allowed_access; s32 parent_fd;}`. A process must set `no_new_privs` before `landlock_restrict_self`. These facts are from the kernel documentation (`Documentation/userspace-api/landlock.rst`), which this run could not fetch (no network); the implementer verifies each constant against it before the first commit (task 1.1).
- seccomp classic BPF: `sock_filter {u16 code; u8 jt; u8 jf; u32 k;}`, `sock_fprog {u16 len; sock_filter *filter;}`, `prctl(PR_SET_SECCOMP=22, SECCOMP_MODE_FILTER=2, &prog)`. The filter reads `struct seccomp_data` (`nr` at offset 0, `arch` at 4, `args[]` from 16). `SECCOMP_RET_ERRNO = 0x00050000`, `SECCOMP_RET_ALLOW = 0x7fff0000`, `SECCOMP_RET_KILL_PROCESS = 0x80000000`. `AUDIT_ARCH_X86_64 = 0xC000003E`, `AUDIT_ARCH_AARCH64 = 0xC00000B7`.
- `bwrap`: `--ro-bind-data FD DEST` copies the descriptor's content to a read-only file; `--json-status-fd` is already used; `--unshare-all` includes user, IPC, PID, network, UTS and cgroup (try) namespaces.

### Reconciliation with requirements

- Requirement 4 (fail closed) and Requirement 10 (order) are one mechanism: the shim's step list refuses at the first failure and starts nothing.
- Requirement 6.8 keeps the trusted receipt directory outside every bind, as `census` Requirement 6.9 says, and adds the Bridge digest to the receipt. It does not move the receipt into the sandbox's reach.
- Requirement 12 changes `procguard.py`, which the census and guard-drill specs list as off limits. The spec-delta section records the lift.

## Architecture

```mermaid
flowchart LR
  E[Engine gate] -->|launcher prefix, stdin payload| S[Supervisor outside sandbox]
  S -->|--ro-bind-data: shim, modules, payload, run id| B[bwrap]
  B --> G[Guest_Shim]
  G -->|steps 2-9: close fds, no_new_privs, Landlock, seccomp| G
  G -->|guard stdin/out/err pipes| C[Guard_Command]
  G ==>|Bridge: length-prefixed JSON| S
  B -.->|--json-status-fd: startup and exit-code| S
  S -->|stdout/stderr replay, receipt with bridge digest| E
```

### Trust boundaries

- The Supervisor trusts only: its own policy, the `bwrap` status stream, and Bridge records that pass the strict parser. It reads no file the sandbox wrote.
- The Guest_Shim is the guard's parent, not its sibling. It remains trusted code, but after step (11) it shares the guard's PID namespace and Landlock domain, runs with `PR_SET_DUMPABLE=0`, and is subject to interference by the guard (a signal, a stop). The PID namespace hides host processes. The SIGNAL scope does not stop the guard from signalling the shim inside the shared domain, so the Supervisor accepts no completion for a signalled shim and refuses a stopped shim at its deadline (Requirements 3.5 and 8.9). The shim is not a defence against a guard that has already broken the sandbox; D6 keeps the verdict independent of it.
- The Guard_Command is untrusted. It sees: Scratch, the read-only system folders, `/dev/null`, `/dev/zero`, `/dev/urandom`, `/dev/random`, three pipes, and (under the three required options) a read-only view of its own private `/proc`: nothing else.

### Ordering rules

1. During validation preparation the supervisor records each source's `(st_dev, st_ino)`, pins it by an `O_PATH | O_NOFOLLOW` component walk and compares the leaf with that recorded identity. It then validates the argument list (`check_argv`, the new Alias and Receiver checks) against those same retained objects, using the inode ancestry captured by the descriptor walk and the pinned mount ID, and never reopens the source spelling. Every bind occurrence uses its retained descriptor, and pins close exactly once on failure (Requirement 7.6). Both bind sources and destinations are checked against Protected_Locations.
2. The supervisor reads the payload (bounded) before `bwrap` starts, so the sandbox never reads the host's standard input.
3. Inside the shim the order is fixed (Requirement 10.1) and is a tuple constant, `guest.STEPS`, that a test compares with the requirement.
4. Landlock is applied before seccomp, because applying Landlock needs `landlock_*` and `prctl`, which stay allowed, and because a failed Landlock must be reported with a record that seccomp does not affect. seccomp is applied last so that nothing after it can undo a previous layer.

## Components and Interfaces

### Module list

New package `apps/guarddrill/guarddrill/linuxiso/`:

| File | Runs where | Purpose |
|---|---|---|
| `landlock.py` | inside the sandbox (data bound) and in tests | detect ABI, `features(abi)`, build and apply the ruleset. No `guarddrill` import. |
| `seccomp.py` | inside the sandbox and in tests | build and install the BPF filter. No `guarddrill` import. |
| `bridge.py` | both sides | encode and parse Bridge_Records, `BridgeError`, state machine. No `guarddrill` import. |
| `guest.py` | inside the sandbox | `STEPS`, `main(argv)`. |
| `aliases.py` | supervisor and tests | `resolve_identity`, `is_alias_of`, `parse_mountinfo`, `overlay_dirs`. |
| `receivers.py` | supervisor and tests | `RECEIVER_HANDLING`, `scrub_environment`, `refuse_special_bind`. |
| `supervisor.py` | outside | `run(policy, command, cwd, receipt)`: build argv, start `bwrap`, read the Bridge and the status stream, replay output, publish receipt. The census launcher and `isolate.py` both call it. |
| `digests.json` | data | SHA-256 of `landlock.py`, `seccomp.py`, `bridge.py`, `guest.py`. A test recomputes it. It is a consistency check, not a trust root (Design decision 2). |

Edited files are listed in Requirement 14.3.

### Interfaces (signatures only)

```python
# landlock.py   (stdlib + ctypes only)
SYS_CREATE, SYS_ADD_RULE, SYS_RESTRICT = 444, 445, 446
def detect_abi(syscall=None) -> int                      # 0 = unavailable; raises DetectionFailure
def features(abi: int) -> Features                       # fs: frozenset[str], net: frozenset[str], scope: frozenset[str]
def attr_size(abi: int) -> int                           # 8 | 16 | 24
@dataclass(frozen=True)
class Rule: path: str; access: frozenset[str]
def build_rules(read_exec: Sequence[str], scratch: Sequence[str], devices: Mapping[str, frozenset[str]], abi: int) -> list[Rule]
def apply(rules: Sequence[Rule], abi: int, syscall=None) -> Applied   # Applied: handled, applied, not_supported, covered_by
class LandlockError(Exception): ...

# seccomp.py
DENIED: tuple[str, ...]                                  # Requirement 9.2, ordered
def syscall_table(arch: str) -> Mapping[str, int]        # x86_64, aarch64; raises UnsupportedArch
def build_program(arch: str) -> bytes                    # the packed sock_filter array
def install(program: bytes, prctl=None) -> None          # raises SeccompError

# bridge.py
MAX_RECORD_BYTES = 65536; MAX_BRIDGE_BYTES = 2 * 4 * ((GUARD_OUTPUT_CAP + 2) // 3) + MAX_OUTPUT_RECORDS * 256 + 8 * (MAX_RECORD_BYTES + 4); MAX_CHUNK = 32768
KINDS: Mapping[str, tuple[tuple[str, type | tuple], ...]]   # the fixed schema
def encode(seq: int, kind: str, **fields) -> bytes
class Reader:                                              # incremental, state machine
    def feed(self, data: bytes) -> list[dict]              # raises BridgeError
    def finish(self) -> list[dict]                         # raises BridgeError unless `end` seen
def stream_digest(records: Sequence[dict]) -> str          # SHA-256 over canonical JSON

# aliases.py
def resolve_identity(path: str, *, stat=os.stat) -> tuple[int, int] | None
def is_alias_of(candidate: str, protected: Sequence[str], *, mountinfo: str | None = None, ...) -> str | None   # the route name or None
def parse_mountinfo(text: str) -> list[MountEntry]       # raises MountInfoError
def overlay_dirs(entry: MountEntry) -> list[str]

# guest.py
STEPS: tuple[str, ...]
def main(argv: list[str]) -> int

# supervisor.py
def run(policy, command, cwd, receipt, *, spawn=subprocess.Popen) -> int
```

### The shim steps and records

| Step | Action | Record sent | On failure |
|---|---|---|---|
| 1 | open the Bridge (descriptor number from `--bridge-fd`) | `hello` | exit 125 (no record possible) |
| 2 | `dup2(/dev/null)` on 0, 1, 2; close the rest but the Bridge | none | `refused` `fds` |
| 3 | list what was found and closed | `fds` | `refused` `fds` |
| 4 | read `/.rr/payload`, `/.rr/run`, the modules | none | `refused` `read` |
| 5 | `PR_SET_DUMPABLE 0`, `PR_SET_NO_NEW_PRIVS 1` | none | `refused` `prctl` |
| 6 | Landlock (required mode) | none | `refused` `landlock` |
| 7 | report Landlock | `landlock` | (cannot fail) |
| 8 | seccomp | none | `refused` `seccomp` |
| 9 | report seccomp | `seccomp` | (cannot fail) |
| 10 | create stdin, stdout, stderr pipes | none | `refused` `pipes` |
| 11 | `subprocess.Popen(cmd, close_fds=True, ...)` | `started` | `refused` `spawn` |
| 12 | poll the guard's pidfd and its pipes; coalesce output to 32,768 bytes or 20 ms; cut each stream at `GUARD_OUTPUT_CAP` and the output-record budget (excess is drained and marked `truncated`); after the guard exits, stop feeding stdin and drain: a pipe with no writer to EOF, a pipe held by a live descendant cut after 100 ms, every stream cut within 2 seconds | `output`... | `refused` is impossible after `started`; an error sends `exit` with `code: null` |
| 13 | send the guard's actual exit status; a pipe writer held by a detached descendant never delays it | `exit`, `end` | |

After step 6 the shim can no longer read `/.rr`, and can read `/proc` only through the fresh private read-only grant. Anything it still needs (the pipes, the Bridge descriptor, `subprocess` internals already imported) is held open or imported in step 4. A test (`test_census_guest.py::test_shim_imports_everything_before_landlock`) runs the shim with a wrapper that fails any `import` after step 5.

### Landlock policy (exact)

Handled file system rights: every right of the detected ABI (13 at ABI 1, plus `REFER` at 2, `TRUNCATE` at 3, `IOCTL_DEV` at 5). Handled network rights at ABI 4 or more: `NET_BIND_TCP`, `NET_CONNECT_TCP`. Handled scopes at ABI 6 or more: `ABSTRACT_UNIX_SOCKET`, `SIGNAL`. A handled right with no rule is denied.

| Rule path (inside the sandbox) | Rights granted | Source |
|---|---|---|
| each existing of `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64` (resolved) | `EXECUTE`, `READ_FILE`, `READ_DIR` | `isolate.READ_ONLY_SYSTEM` |
| each existing of `/etc/ld.so.cache`, `/etc/ld.so.conf`, `/etc/ld.so.conf.d`, `/etc/alternatives`, `/etc/localtime` | `EXECUTE`, `READ_FILE`, `READ_DIR` | `isolate.ETC_ENTRIES` |
| `sys.prefix` and `sys.base_prefix`, resolved | `EXECUTE`, `READ_FILE`, `READ_DIR` | the interpreter binds |
| the run's working folder (`cwd`, resolved) | every handled right except `MAKE_CHAR`, `MAKE_BLOCK`, `IOCTL_DEV` | the one writable bind |
| `/tmp` (private `tmpfs`) | the same | `--tmpfs /tmp` |
| `/dev/null` (the file) | `READ_FILE`, `WRITE_FILE`, `TRUNCATE` (when handled) | fixed |
| `/dev/zero`, `/dev/urandom`, `/dev/random` (the files) | `READ_FILE` | fixed |
| everything else, including `/`, `/dev`, `/dev/shm`, `/sys`, `/run`, `/var`, the home folder, `/.rr` | nothing | |

Never granted on any path: `MAKE_CHAR`, `MAKE_BLOCK`, `IOCTL_DEV`. Network: no `NET_PORT` rule. `build_rules` takes the already validated bind destinations, so a rule path that was not validated is a programming error and refuses (Requirement 2.7).

Landlock judges the resolved object and the access requested, not the path spelling. A fresh private `/proc` (`--proc /proc`, `--unshare-all`, `--cap-drop ALL`) gets `READ_FILE` and `READ_DIR` only. It exposes the private PID namespace's entries, PID 1 and shim `cmdline` and `status`, `/proc/self/mountinfo`, `/proc/self/maps`, `/proc/cmdline` and `/proc/sys/*` reads; PID 1's `environ`, `maps`, `mem` and `fd`/`root`/`cwd` targets are denied by Landlock ptrace scoping, and the shim's by non-dumpable plus no capabilities. A later mount or symlink at or below `/proc` removes the grant. A route through `/proc/self/root/...`, `/proc/thread-self/root/...`, `/proc/<pid>/cwd/...`, `/proc/<pid>/fd/<n>`, `/dev/fd/<n>` or `/dev/stdin` can nevertheless succeed when its resolved target already has a grant or is an available guard pipe. `readlink /proc/self/exe` can also succeed. A route to an ungranted protected file remains denied. Missing namespace paths may return `ENOENT`; an ungranted content read returns `EACCES`. `/etc/passwd`, `/etc/resolv.conf`, `/etc/ssl` and `/sys` have no content grants. A network attempt is constrained by the private network namespace and, at ABI 4 or later, the Landlock TCP policy. These are access-specific behaviours, not blanket failures for every operation involving those path strings. They are listed in the census README's compatibility note and are not isolation limits.

Landlock does not mediate `stat()` metadata queries or `inotify_add_watch()` registration. These calls can succeed on visible objects whose file contents cannot be read. They do not confer content read or write grants. Read-only mounts still constrain metadata modification; private tmpfs objects can have mutable metadata. The seccomp filter denies `fanotify_init` and allows `personality` only for the full argument value `PER_LINUX` (zero).

### The bridge (exact)

```
frame   = length:u32-be  payload:length bytes          1 <= length <= 65536
payload = UTF-8 JSON object, no NaN/Infinity, no duplicate keys, depth <= 4
record  = {"v":1, "seq":<int>, "kind":<kind>, ...kind fields}
```

| kind | fields (all required, no others) |
|---|---|
| `hello` | `run` str (32 hex), `pid` int > 0 |
| `landlock` | `mode` `required`\|`opt-out`, `abi` int 0..16, `handled` list[str], `applied` list[str], `not_supported` list[str], `covered_by` map[str,str] |
| `seccomp` | `arch` str, `denied` list[str], `clone3` `"ENOSYS"` |
| `fds` | `open` list[int], `closed` list[int] |
| `started` | `argv0` str (at most 300 characters) |
| `output` | `stream` `stdout`\|`stderr`, `b64` str (decodes to at most 32768 bytes), `truncated` bool |
| `exit` | `code` int 0..255 or null, `signal` int 1..64 or null (exactly one is non-null, unless the shim failed to wait: both null) |
| `refused` | `step` str, `reason` str (at most 300 characters) |
| `end` | `records` int |

State machine: after `hello`, exactly one each of `landlock`, `seccomp` and `fds` precede `started`, in any order; then `output`* `exit` `end`. A refusal before `started` may carry only the evidence already available, followed by `refused` and `end`, with no `exit`. Duplicate or missing evidence, out-of-order records and incomplete streams refuse. The reader tracks `seq`, the byte total and the state. In `bridge.py` the Reader accepts `end` straight from `running`, without `exit`; the supervisor (`supervisor.py`) rejects such a stream later, so the missing `exit` is refused at the supervisor layer and not by the Reader. Every other violation in the Reader raises `BridgeError(code)`, where `code` is one of a closed list (`frame`, `size`, `json`, `schema`, `order`, `seq`, `total`, `eof`) so a reason text never carries bridge content.

### The Supervisor flow

1. Parse the policy (`LaunchPolicy.from_json`, version 2). Read the payload from standard input, at most `MAX_PAYLOAD_BYTES`. An `OSError` or `ValueError` while reading, including after a partial read, refuses with `payload unreadable`; no partial payload is launched.
2. `build_launch` as today, then pin and validate as Ordering rule 1 states: identities recorded, pins retained, and `check_argv` with the Alias and Receiver checks judged on the same retained objects. Refuse on any mismatch.
3. Create the Bridge pipe (`os.pipe`, close-on-exec), the status pipe, and memfd or pipe descriptors for the `--ro-bind-data` entries (shim modules, `payload`, `run`). `pass_fds` is exactly: bridge write, status write, the pinned bind fds, the data fds. The supervisor's stderr goes only through its stderr mapping, never in `pass_fds`, and each owned reader is closed exactly once.
4. Start `bwrap --json-status-fd S ... --ro-bind-data F /.rr/guest.py ... -- python -I /.rr/guest.py --bridge-fd B --mode required|opt-out --ro ... -- COMMAND`.
5. Read the Bridge and the status stream, with the existing size bound on the status and the Bridge cap. On a refused record or a parse error: kill the sandbox, publish no completion, return 125. Supervision and waiting run under a deadline (the caller's timeout up to 3,600 seconds, default 3,600). On timeout the supervisor kills the sandbox, bounds each reap wait to one second, publishes no completion and refuses with `isolation supervisor deadline exceeded` (125). The deadline does not bound a blocking trusted-host payload read or output replay.
6. Before accepting completion, require independently: exactly one of each evidence record before `started`; the effective Landlock mode; ABI >= 1 in `required` mode, or ABI 0 with empty handled and applied lists in `opt-out` mode (an opt-out request on an ABI >= 1 host has effective mode `required`); the exact ordered seccomp `DENIED` list for the reported architecture; `fds.open == fds.closed`; the full ordered rights for the reported ABI minus explicit withheld rights; and, in `required` mode, nonempty applied paths including the private `/tmp` (Requirement 6.11). The bridge run id and the waited, status and record exit checks stay mandatory.
7. Replay `output` records to the supervisor's own standard output and error. Compare the `exit` record to the status exit code. Publish the receipt (with the Bridge digest). Return the exit code.

`bwrap` consumes the bind and data descriptors during setup. The bridge descriptor is the only one that `bwrap` leaves for the shim, and the shim closes everything else at step 2. A test proves the guard's descriptor table (Requirement 6.2).

### The alias scanner

`is_alias_of(candidate, protected, mountinfo)` returns the route or None. It does three independent checks and refuses on any:

1. **Lexical and `/proc` routes.** The original route is checked before canonical rewriting: resolution inspects each component, symlink expansion and parent step so that a runtime route cannot be erased by normalisation (Requirement 7.10). The candidate (normalised) lies under `/proc`, `/sys`, `/run`, `/var/run`, `/dev/shm`, `/dev/mqueue` or is `/dev/fd/...`: refused whatever it names (`route = "runtime folder"`). `/proc/self/root`, `/proc/<pid>/root`, `/proc/<pid>/cwd` and `/proc/<pid>/fd/<n>` are named separately for the message.
2. **Identity.** `is_alias_of` resolves links internally before judging identity and ancestry, and does not lexically collapse `..` before resolving a link, so a symlink followed by `..` keeps its kernel meaning (Requirement 7.1). `resolve_identity` opens each component with `O_PATH | O_NOFOLLOW`, then compares `(st_dev, st_ino)` of the candidate and of each of its ancestors (walked through `..` on the descriptor) with the identity of each Protected_Location. A bind mount shows the same pair at two paths, so the alias is caught. A candidate that lies under an object with a protected identity is an alias too.
3. **Mount table.** `parse_mountinfo` reads `/proc/self/mountinfo` (fields: mount id, parent id, `major:minor`, root, mount point, options, optional fields, `-`, fs type, source, super options). A source whose mount has the same `major:minor` as a Protected_Location's mount and a `root` that equals or contains the Protected_Location's root is an alias (bind mount through another path). For `overlay`, the super options `lowerdir=a:b`, `upperdir=`, `workdir=` are split and each directory compared by identity: a candidate in an overlay that has a Protected_Location as a layer is an alias. A malformed or unreadable table raises `MountInfoError`, and the caller refuses (fail closed). A launcher started inside another mount namespace is judged by this table and by identity only.

The scanner runs on the host before launch. Inside the sandbox, Landlock judges the resolved object, so a protected target stays denied by any route. An allowed target does not become forbidden merely because it was reached through proc or an fd link.

### Receiver handling

| Class | Handling | Mechanism | Test |
|---|---|---|---|
| open descriptors passed in | closed | `pass_fds` is exact; the shim closes all but the Bridge; the guard spawns with `close_fds=True` | `test_leaked_fd_in_the_guest_is_closed` |
| inherited sockets | refused / made unreachable | no socket passed; `*_SOCK`, `*_SOCKET`, `*_ADDRESS`, `SSH_AUTH_SOCK`, `DBUS_*`, `XDG_RUNTIME_DIR` dropped; socket bind refused; abstract sockets in the network namespace and (ABI 6) scoped | `test_inherited_socket_is_not_reachable` |
| shared memory, `/dev/shm`, SysV, POSIX | unreachable | own IPC namespace, own `/dev/shm`, no host bind, no Landlock rule | `test_host_shm_segment_is_unreachable` |
| message queues, `mqueue` | unreachable | own IPC namespace, no `mqueue` mount | `test_host_message_queue_is_unreachable` |
| environment files | refused | census: allowlist (`GUARD_ENV_KEEP` and fixed entries), path-valued variables confined to Scratch or `/dev/null`, startup-file variables dropped. Plain backend: a bounded explicit allowlist that keeps the Engine's synthetic credential and its disabled git credential helper, sets `HOME` and `TMPDIR` to the private `/tmp`, and keeps only `PATH` entries under bound folders (Requirements 8.6 and 8.12). Both drop `PULSE_SERVER`, `WSL_INTEROP` and every `*_SERVER` | `test_env_file_variables_do_not_reach_the_guard`, `test_real_hook_receives_the_synthetic_credential` |
| cgroup files | unreachable | no `/sys`, own cgroup namespace, no Landlock rule | `test_cgroup_files_are_unreachable` |
| special-file binds | refused | `_pin_fd` accepts only directories and regular files; sockets, FIFOs, devices refused earlier | `test_special_file_binds_refused` |
| other processes (as writer) | denied for host processes; the shim is refused, not shielded | `ptrace`, `process_vm_*` by seccomp; the PID namespace hides host processes and the Landlock SIGNAL scope (ABI 6) limits signals to the domain. The guard can still signal its shim parent in the shared domain: a signalled shim yields no accepted completion and a stopped shim a bounded supervisor refusal | `test_ptrace_denied`, `test_stopped_or_signalled_shim_is_a_bounded_refusal` |

`receivers.RECEIVER_HANDLING` holds this table and the README prints it.

### The seccomp filter

Program shape (one straight-line classic BPF program):

```
ld  [arch]; jne ARCH, KILL_PROCESS
ld  [nr]
(x86_64 only)  jge 0x40000000 -> EPERM        # x32 bit
for each denied name n:  jeq n -> EPERM
jeq clone:   ld [args0]; jset NS_FLAGS -> EPERM; ALLOW
jeq clone3 -> ERRNO(ENOSYS)
jeq personality: ld [args0] (both 32-bit words); any non-zero -> EPERM; ALLOW
jeq socket | socketpair: domain (both words) must be 1, 2, 10 or 16, else EPERM;
                         domain 16 also needs protocol (both words) 0 (NETLINK_ROUTE), else EPERM; ALLOW
ALLOW
```

`NS_FLAGS` is `CLONE_NEWNS | CLONE_NEWCGROUP | CLONE_NEWUTS | CLONE_NEWIPC | CLONE_NEWUSER | CLONE_NEWPID | CLONE_NEWNET`. The instruction count is verified at build time to be below `BPF_MAXINSNS` (4096), and the build refuses a longer program. Denied names that do not exist on an architecture (no `io_uring` number on a very old table) are skipped only if the table lists them as absent; an unknown name is a build error.

| Denied (`EPERM`) | Why Landlock does not cover it |
|---|---|
| `ptrace`, `process_vm_writev`, `process_vm_readv` | act on another process, not on a path |
| `keyctl`, `add_key`, `request_key` | the kernel key store, not a file |
| `bpf`, `perf_event_open`, `userfaultfd` | kernel objects, large attack surface |
| `mount`, `umount2`, `pivot_root`, `chroot`, `fsopen`, `fsconfig`, `fsmount`, `fspick`, `move_mount`, `open_tree`, `mount_setattr` | change the mount tree that Landlock judges |
| `unshare`, `setns`, `clone` with `CLONE_NEW*` | give a new namespace and, in a new user namespace, new capabilities |
| `io_uring_setup`, `io_uring_enter`, `io_uring_register` | ring operations bypass several Landlock and seccomp hooks in older kernels |
| `syslog`, `kexec_load`, `kexec_file_load`, `init_module`, `finit_module`, `delete_module`, `acct`, `swapon`, `swapoff`, `reboot`, `iopl`, `ioperm`, `quotactl`, `lookup_dcookie` | host-wide kernel state, not a path (`iopl` and `ioperm` are absent from the aarch64 and generic table and are omitted there) |
| `name_to_handle_at`, `open_by_handle_at` | a file handle names an object without a path walk |
| `fanotify_init` | a filesystem notification group; `stat` and `inotify_add_watch` are not denied (see the compatibility note) |
| `personality` with any value but `PER_LINUX` (0) | execution-domain flags such as `READ_IMPLIES_EXEC` |
| `socket`, `socketpair` with a family other than AF_UNIX, AF_INET, AF_INET6 or AF_NETLINK with protocol NETLINK_ROUTE | AF_VSOCK and AF_ALG are covered neither by the private network namespace nor by Landlock |
| `clone3` (`ENOSYS`) | namespace flags are in a struct the filter cannot read; `ENOSYS` makes glibc use `clone` |

### procguard on Linux (Requirement 12)

`_start_posix` builds the argv `bwrap --dev-bind / / --unshare-pid --unshare-ipc --unshare-net --unshare-cgroup-try --die-with-parent --proc /proc --tmpfs /run [--tmpfs /var/run] --chdir CWD -- COMMAND` (`--tmpfs /var/run` only when `/var/run` is a real directory, since on most systems it is a symlink to `/run`) when `bwrap` works (a one-time probe, cached, runs `bwrap ... -- true`). The existing process group, subreaper and the poll thread stay. When the probe fails, the call raises `ContainError("pid namespace unavailable")` and the caller answers DID NOT RUN. Because the kernel kills every process of a PID namespace when its init exits, a descendant cannot survive, whatever it changes about itself between two polls, and a descendant cannot be adopted by the engine, since it is re-parented to the namespace init. A service or broker under `/run` or `/var/run`, or one on an abstract socket, cannot be asked to start a process outside the namespace, because those paths are hidden, the abstract sockets are not reachable (new network namespace) and the bus variables are dropped. A broker reached through another filesystem socket is still reachable, because `/` is bound with `--dev-bind`: a tmux or editor server under `/tmp` or the home folder can start a process outside the namespace. That is an accepted limit, stated in `LIMIT_TEXT` and the skeleton README as `(on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder)`.

This is a decision with a cost: it makes `bwrap` and a user namespace required for the Linux gate runs, where today the gate runs on any Linux. The spec records the choice under Open questions.

### procguard inside an equivalent sandbox (Requirement 12.7 and 12.8, job NG)

**Finding.** The exhibit-self recipe runs `redrabbit drill --gates examples full` inside `isolate.py --backend bwrap`. Every gate answer was DID_NOT_RUN (`containment failed: pid namespace unavailable`, `baseline is red`). The cause is the composition of two correct layers. `isolate.py` starts the engine under `bwrap --unshare-all --cap-drop ALL`, and the shim installs the seccomp program before it execs the engine (`seccomp.py` `DENIED` at line 82 names `unshare`, `setns`, `mount`, `pivot_root`, `chroot`; `clone3` answers `ENOSYS` at line 181; `clone` with any `NS_FLAGS` bit answers `EPERM` at lines 200 to 202). The gate's own `bwrap --unshare-pid ...` (`procguard.py` line 405, probed at 434 and used at 467) needs a user namespace, `mount` and `pivot_root`, so it fails with `Creating new namespace failed: Operation not permitted`, the probe caches False and `_start_posix` raises `ContainError`.

**Options.**

| | (a) outer creates the gate's namespaces before the filter | (b) the gate detects an equivalent sandbox and skips the inner `bwrap` | (c) the outer filter allows the namespace calls for the gate launcher only |
|---|---|---|---|
| Target keeps every restriction | Only if a broker outside the filter starts each gate command and re-applies the filter inside. | Yes, by construction: the command is a descendant of the filtered engine and inherits the filter. | No. A filter is inherited by all descendants and cannot name a process. The launcher is the parent of the target, so what the launcher may do the target may do, unless `bwrap --seccomp` adds a second filter. The launcher also needs `mount` and `pivot_root`, which Landlock forbids to the domain. |
| Change size | New broker channel, new process outside the filter, per-command (the namespaces must be per worktree and per run). | One function and one branch in `procguard.py`. No change to the filter, the Supervisor or `isolate.py`. | Relaxes the filter for the whole engine tree (git, pytest, the drill), then depends on a second filter for the target. |
| Provable by a test | Hard: the broker is the new attack surface. | Yes: unit tests over injected kernel facts, and a real test inside `isolate.py` in which the target tries each forbidden call. | Yes, but the proof is that something weaker holds. |
| Cost | Largest. | Gate commands lose the per-run PID namespace. | Weaker filter for everything the engine runs. |

(a) as worded cannot be done where the engine already runs under the filter: the engine and its gate commands start after the shim, so the namespaces would have to come from a helper outside the filter. That helper is a new way out of the sandbox and is not worth building when the outer `bwrap --unshare-all` already created a PID, IPC, network, UTS, cgroup and user namespace around the engine. (c) cannot keep the target restricted, for the reason in the table. (b) is chosen.

**What (b) gives up, stated.** In a `bwrap` run the kernel kills every process of the gate's PID namespace when its init exits. In an equivalent-sandbox run there is no per-run namespace. The second layer carries the weight: own session and process group killed with `SIGKILL`, the engine as child subreaper, the poll thread, and the killing of every recorded descendant. A descendant that escapes the record (it forks and leaves the session between two polls) is adopted by the engine, is not recorded, is in another session, and so makes `run_contained` raise `ContainError` (answer DID_NOT_RUN); it is left running and dies with the outer sandbox (`--die-with-parent`). The verdict is never given for such a run. Surviving processes stay inside the outer sandbox, which `isolate.py` creates with its own PID namespace.

**The check (`procguard._sandbox_problems`).** It is used only when the `bwrap` probe has failed, so a host where the inner `bwrap` works keeps its stronger isolation. It reads the engine's own kernel state, never a marker, and returns the list of what does not hold (empty means equivalent):

1. `/proc/self/status`: `NoNewPrivs` 1, `Seccomp` 2, `CapEff` all zero. (A filter exists, nothing can regain privileges, no capability is held.)
2. `/proc/1/comm` is `bwrap`, `/proc/1/status` has `PPid` 0, and the engine's own pid is not 1. (The engine is in a PID namespace of its own whose init is a `bwrap`, whose `--die-with-parent` and namespace init death kill the tree.) The `ns` link of process 1 is not readable under the shim, so the check does not compare namespace inodes.
3. `/proc/net/dev` lists only `lo` and `/proc/net/route` has only its header. (The same network exposure as `--unshare-net`.)
4. `/run` and `/var/run` are absent or empty. (The same hiding of service sockets as `--tmpfs /run`.)
5. A child started with `sys.executable -c` gets `EPERM` from `unshare(CLONE_NEWUSER)`, `unshare(CLONE_NEWPID)`, and from the raw `clone` syscall with each of the two flags. Any other result, including a created namespace, fails the check. The probe runs in a child, so a probe that unexpectedly succeeds changes nothing in the engine.

The result is cached with the `bwrap` probe and cleared by `_reset_pidns_probe`. The environment scrub (`DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `SSH_AUTH_SOCK`) applies to both modes. `procguard.containment_mode()` reports `"bwrap"`, `"sandbox"` or `None`, so a test can state which path ran.

**Tests.** Pure: each fact failing makes `_sandbox_problems` non-empty (reader injected), the mode choice (`bwrap` preferred, sandbox second, `ContainError` last). Real, Linux with `bwrap`: inside `isolate.py --backend bwrap`, `run_contained` runs a gate-like command and answers; a target started by it is shown by its own `/proc/self/status` and syscalls to have `NoNewPrivs`, `Seccomp: 2`, no capability, `EPERM` for user and PID namespace creation by `unshare` and `clone`, no usable network; a descendant that double-forks is DID_NOT_RUN. The exhibit-self recipe is run end to end and its answers compared with `results-before/drill-record.json`.
## Data Models

### Policy version 2 (`LaunchPolicy`)

The fields of version 1 plus `landlock` (`"required"` or `"opt-out"`). `from_json` accepts version 2 only; version 1 is refused. `to_json` stays canonical and bounded.

### IsolationState

Adds `landlock_mode: str = "required"` and `landlock_abi: int = -1`. `-1` means "not measured"; a passed self-test holds the real ABI.

### Guard_Record isolation object

```
"isolation": {"backend": "bwrap", "self_test": "passed", "platform": "linux",
  "landlock": {"mode": "required", "abi": 6, "handled": [...], "not_supported": [], "covered_by": {}},
  "seccomp": {"arch": "x86_64", "denied": [...], "clone3": "ENOSYS"},
  "bridge": {"records": 9, "sha256": "..."}}
```

### Constants

`MAX_RECORD_BYTES = 65536`, `MAX_OUTPUT_RECORDS = 8192` (4,096 per stream, including a reserved truncation record), `MAX_BRIDGE_BYTES = 2 * 4 * ((GUARD_OUTPUT_CAP + 2) // 3) + MAX_OUTPUT_RECORDS * 256 + 8 * (MAX_RECORD_BYTES + 4)` (5,417,680), `MAX_CHUNK = 32768`, `GUARD_OUTPUT_CAP = 1048576` (per stream), `MAX_PAYLOAD_BYTES = 1048576`, `REASON_LIMIT = 300`.

## Correctness Properties

PBT applies to the bridge codec and parser, the feature table, the BPF encoder, the mount table parser, the alias check over generated spellings, the environment scrubber and the policy codec. It does not apply to real kernel behaviour (Landlock, seccomp, `bwrap`), which has example tests under the real sandbox.

### Property 1: The bridge parser accepts exactly what the encoder makes

*For any* valid sequence of records, `Reader.feed(encode(...))` returns equal records; *for any* byte string or single-byte mutation of a valid stream, the parser returns the records of a valid stream or raises `BridgeError`, and never another exception. **Validates: Requirements 5.1 to 5.9**

### Property 2: Unknown or duplicate fields never parse

*For any* valid record with one added key, one removed key, one duplicated key or one value of another type, the parser raises `BridgeError("schema")` or `("json")`. **Validates: Requirements 5.3, 5.4**

### Property 3: The feature table is monotone

*For any* `a <= b`, `features(a)` is a subset of `features(b)`, and `attr_size` is non-decreasing. **Validates: Requirements 1.3, 1.4**

### Property 4: The policy never grants a device right or an unlisted path

*For any* validated bind list and ABI, `build_rules` contains no rule with `MAKE_CHAR`, `MAKE_BLOCK` or `IOCTL_DEV`, no rule on a path outside the validated destinations, `/tmp` and the four device files, and exactly one write rule per Scratch root. **Validates: Requirements 2.2 to 2.5, 2.7**

### Property 5: Missing features are recorded

*For any* ABI from 0 to 7, `apply` (with a fake `syscall`) returns `not_supported` equal to the features of the maximum ABI minus those of the detected one, and `covered_by` names a layer for each. **Validates: Requirements 1.5, 3.3, 3.5**

### Property 6: Opt-out is honoured only at ABI 0

*For any* ABI and mode, the decision function returns `refuse` for (ABI 0, required), `opt-out` for (ABI 0, opt-out) and `apply` for every ABI >= 1 whatever the mode. **Validates: Requirements 4.1, 4.2**

### Property 7: The BPF program matches a model

*For any* syscall number and architecture value, a Python interpreter of the encoded program returns `EPERM` for exactly the denied set (and for x32 numbers), `ENOSYS` for `clone3`, `KILL_PROCESS` for a foreign architecture, `EPERM` for a `personality` argument other than zero (both halves) and for a `socket` or `socketpair` family or netlink protocol outside the allowed set, and `ALLOW` for every other number. **Validates: Requirements 9.2 to 9.5, 9.10**

### Property 8: An alias spelling is refused as the plain path is

*For any* spelling of a Protected_Location (extra slashes, `/./`, `a/../`, trailing slash, `/proc/self/root` prefix), `is_alias_of` returns a route. *For any* path with no protected ancestor and no identity match, it returns None. **Validates: Requirements 7.1, 7.2, 7.9, 7.10**

### Property 9: Mount table parsing fails closed

*For any* fixture `mountinfo` line with a changed field count, a missing `-` separator or a bad `major:minor`, `parse_mountinfo` raises `MountInfoError`. **Validates: Requirement 7.5**

### Property 10: The scrubbed environment is a subset of the allowlist with confined paths

*For any* environment, `scrub_environment` returns only allowlisted keys plus the fixed ones, drops every startup-file and `LD_*` variable, and keeps a path value only inside Scratch or `/dev/null`. **Validates: Requirements 8.3, 8.6, 8.12, 8.13**

### Property 11: A refused step starts nothing

*For any* step of the shim and any failure injected there, the guard fixture never runs, a `refused` record with that step is sent and the exit code is 125. **Validates: Requirements 4.1, 10.2**

### Property 12: The policy codec rejects what it should

*For any* policy JSON with an unknown key, a version other than 2, a `landlock` value other than the two, or a non-canonical path, `from_json` raises `PolicyError`; a valid policy round-trips. **Validates: Requirements 4.3, 7.7**

## Error Handling

| Condition | Result | Requirement |
|---|---|---|
| Landlock ABI 0 in `required` mode | exit 125, `refused landlock`, DID NOT RUN `landlock required but unavailable` | 4.1 |
| Landlock ABI 0 in `opt-out` mode | run; `landlock` record `opt-out`; four records of the fact | 4.4 |
| `--allow-no-landlock` with ABI >= 1 | flag ignored with a stderr line; layer applied | 4.2 |
| seccomp install error, unknown architecture | `refused seccomp`, DID NOT RUN | 9.8 |
| a bridge record is malformed, out of order, too big, or the stream ends without `end` | kill, no completion, DID NOT RUN `bridge refused: <code>` | 5.7 |
| `exit` record differs from the status exit code | no completion, 125 | 6.10 |
| supervision or waiting exceeds the deadline (a stopped or signalled shim, an unreapable process) | kill, bounded reaps, no completion, 125, `isolation supervisor deadline exceeded` | 3.5, 6.3, 10.9 |
| payload over the cap | DID NOT RUN `payload over the size cap` | 6.4 |
| module digest differs from `digests.json` | refuse before `bwrap` | 6.5 |
| a bind is an Alias, a socket, a FIFO or a device | `LaunchRefused` with the route | 7, 8.8 |
| mount table unreadable or malformed | `cannot judge the mount namespace view` | 7.5 |
| `bwrap` or the user namespace missing for a gate run | `ContainError("pid namespace unavailable")`, DID NOT RUN | 12.2 |
| the shim raises | `refused` with the step, nothing started | 10.3 |

All reasons are one line, at most 300 characters, with control characters replaced by spaces (`isolation._clean_reason`).

## Testing Strategy

### Rules for every test

- No fake `bwrap` and no fake Landlock for a test that claims an effect: the effect tests run the real tools. Fakes (an injected `syscall`, a fixture `mountinfo`) are used only for the pure parts (detection, tables, parsing, encoding) and are named as such in the test.
- A test that needs `bwrap`, Landlock or seccomp is Linux-only; on a Linux host with `bwrap` it fails, not skips, when the feature is missing, as in the census spec (Requirements 1.6 and 14.6).
- Each Hostile_Target is a stdlib-only Python file written into a temporary Scratch at test time. It reports `{"attempt": "failed"|"succeeded"}` lines and writes a Marker where it succeeds. The test chooses the Marker path outside Scratch before the run and asserts the file does not exist afterwards, and that every canary's SHA-256 is unchanged.
- Hypothesis tests that call git or pytest use `@settings(max_examples=10, deadline=None)`. Pure Hypothesis tests use the defaults.
- AF_UNIX test sockets live in a separately allocated short temporary directory, even when pytest's TEMP or TMPDIR is long. Descriptor-scan coverage is never reduced to make a test pass.

### Test modules (new)

| File | Content | Requirements |
|---|---|---|
| `tests/census/test_census_landlock.py` | detection, table, attr size, rules, record, opt-out decision, no-retry | 1, 2, 3, 4 |
| `tests/census/test_census_landlock_real.py` | confinement to Scratch, `/proc`, `/.rr`, TCP, scope, covering layers, never-starts | 1.6, 2, 3, 4 |
| `tests/census/test_census_bridge.py` | framing, caps, schema, parser limits, state machine, static no-eval | 5 |
| `tests/census/test_census_bridge_real.py` | descriptor table, payload through bind-data, output only in records, forged records, run id | 6 |
| `tests/census/test_census_aliases.py` | identity, routes, mountinfo, overlay, normalisation, fail closed | 7 |
| `tests/census/test_census_aliases_real.py` | seven marker-never-written tests, one per route | 7.8 |
| `tests/census/test_census_receivers.py` | table completeness, descriptor closing | 8 |
| `tests/census/test_census_receivers_real.py` | socket, shm, mqueue, env, cgroup under real `bwrap` | 8 |
| `tests/census/test_census_seccomp.py` | encoder, denied set, architecture, record, install failure | 9 |
| `tests/census/test_census_seccomp_real.py` | one EPERM test per call, clone flags, smoke test, hostile target | 9 |
| `tests/census/test_census_guest.py` | step order, failure at each step, imports before Landlock | 10 |
| `tests/census/test_prop_bridge.py`, `test_prop_linuxiso.py` | Properties 1 to 12 | all |
| `tests/census/test_census_isolation_docs.py` | README blocks, removed phrases, staying limits, delta list | 13 |
| `tests/test_isolation_unit.py`, `test_isolation.py`, `test_guard_record.py` | self-test, state, plain backend, record | 11 |
| `tests/census/test_census_scope.py` | import allowlist, edited-file list, conventions, attribution | 14 |
| `skeleton/tests/test_procguard_pidns.py` | namespace argv, unavailable, hostile gate command | 12 |

### Fixtures

Hostile_Targets: `hostile_fs.py` (2.9), `hostile_fd.py` (6.9), `hostile_alias.py <route>` (7.8), `hostile_receivers.py <class>` (8), `hostile_syscalls.py` (9.7), `hostile_gate.py` (12.6). Fixture `mountinfo` texts (bind, overlay, malformed, namespace view). A fake `syscall` that returns a chosen ABI and records calls.

### Not covered by the suite

The suite proves each layer on the host it runs on. It cannot prove a kernel bug in Landlock, seccomp or `bwrap` itself, and it cannot test an ABI that the host lacks except through the fake `syscall` (pure parts) and the test switch that withholds a right. The Driver tasks run the suite on each kernel available and record the ABI.

## Spec delta

This section lists every edit that other specs and files need once this spec is implemented. This spec edits none of them. Each entry gives the file, the region as it is today, and what it becomes. The test `test_census_isolation_docs.py::test_spec_delta_lists_every_removed_limit` reads this list.

### Specs (requirements and design, edited by their owners)

| # | File and region today | Edit |
|---|---|---|
| 1 | `.kiro/specs/guard-drill/design.md`, Open limitations, item 15 ("Isolation is only as good as the host ... The standard library cannot sandbox. The Linux backend needs `bwrap` and unprivileged user namespaces ...") | Replace the Linux sentences with: the Linux backend needs `bwrap`, unprivileged user namespaces and, unless `--allow-no-landlock` is given on a kernel without it, Landlock; every layer is applied by the guest shim and proved by the self-test. Keep the Windows sentences (S1). |
| 2 | the same file, item 16 ("Isolation limits ... They do not block reads of files that the backend leaves visible (on Linux ...)") | Replace the Linux part with the Landlock read policy (design.md of this spec, "Landlock policy"); a proc or fd route to a granted object works and a route to an ungranted protected object stays denied. Keep the sentence about the output excerpt, now: guard output reaches the record only through Bridge `output` records, capped. Keep the Windows sentence. |
| 3 | `.kiro/specs/guard-drill/design.md`, the Linux row of the backend table (around line 169: `bwrap --die-with-parent --new-session --unshare-all ...`) and the paragraph at line 163 | Add the shim, Landlock, seccomp and the Bridge to the row. Remove "The standard library cannot sandbox" and say `ctypes` reaches Landlock and seccomp. |
| 4 | `.kiro/specs/guard-drill/requirements.md`, Requirement 17.1 and Isolation_Self_Test glossary entry (line 66: "canary ... tries to create a marker ... connect ...") | 17.1: the Isolation_Backend also denies reads outside the Landlock read policy and the calls of the seccomp denial list. Glossary: the canary tries the attempts of Requirement 11.1 of this spec. Requirement 17.11 stays true (payload only through the standard input of a process the backend started). |
| 5 | `.kiro/specs/guard-drill/requirements.md`, Requirement 9.14 to 9.16 (isolation select, refuse, start inside) | Add to 9.15 the reasons `landlock required but unavailable` and `isolation step refused`, mapped to the existing `no isolation backend` prefix for the Reason_Code. |
| 6 | `.kiro/specs/census/requirements.md`, Background, the bullet on `isolate.build_bwrap_command` ("... does not clear the environment ... The self-test ... proves writes, network and process escape only, not secret reads.") | Rewrite: the launcher rebuilds the environment from an allowlist, the guest shim applies Landlock and seccomp, and the self-test proves reads, writes, network, aliases, signals, descriptors and the denied calls. |
| 7 | the same file, Scope, "Out of scope: any change to an existing Guard Drill module" and Requirement 14.3 and the Off_Limits_Files list (in `tasks.md` Notes too) | Add the exception: this spec's Requirement 14.3 lists the existing files it edits (`isolate.py`, `isolation.py`, `canary.py`, `record.py`, `model.py`, `census/*` named files, `skeleton/redrabbit/procguard.py`, `headcount.py` `LIMIT_TEXT`, `skeleton/README.md`). `test_census_scope.py::test_no_off_limits_path_is_touched` reads the exception list. |
| 8 | `.kiro/specs/census/requirements.md`, Requirements 3.9 and 3.10 (the allowlist) | Add: no bind source or destination is an Alias (Requirement 7), a runtime folder, a socket, a FIFO or a device; `--ro-bind-data` only under `/.rr`. |
| 9 | the same file, Requirement 6.9 and 8.1 (hostile hook test) | 8.1 gains the attempts of Requirements 2.9, 6.9, 7.8, 8.10 and 9.7 of this spec. Requirement 6.9's receipt text gains the Bridge digest. |
| 10 | `.kiro/specs/census/design.md`, "The runtime launch boundary" (line ~183 to 194), "The real `bwrap` boundary" (line ~327 to 355, including "the self-test does not prove secret reads") and the Testing Strategy line ~848 (hostile fixtures) | Replace "`bwrap` ... does not clear the environment" and "does not prove secret reads"; describe the Supervisor, Bridge and shim; extend the fixture list. |
| 11 | `.kiro/specs/census/tasks.md`, tasks 5.19 (hostile hook test), 5.20 and the Off_Limits list in Notes | Add the extended assertions; reference this spec's tasks for the files. |
| 12 | `.kiro/specs/containment/requirements.md`, AC-41 (the limit text, line ~185) and AC-47 (`procguard.run_contained`, line ~188) | AC-41: the limit text changes `(on Windows all but WMI and the Task Scheduler, on Linux all)` to `(on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder)`, and drops `or that the engine adopted on Linux`. AC-47: Linux runs in a PID namespace (Requirement 12 of this spec). |
| 13 | `.kiro/specs/containment/design.md`, "Linux, second layer" (line ~276), "Remaining limits" (line ~279) and the `LIMIT_TEXT` section (line ~401) | Rewrite the Linux paragraph to the PID namespace; remove the Linux limits from "Remaining limits"; update the limit text quoted at 401 word for word. |
| 14 | `.kiro/specs/containment/tasks.md`, tasks 11.1 (limit text) and the procguard task (line ~367) | Update the quoted text and the Linux description. |

### Code texts and READMEs (edited by this spec's tasks, listed here for the test)

| # | File and region today | Edit |
|---|---|---|
| 15 | `skeleton/redrabbit/procguard.py`, module docstring: the "Linux:" bullets (new session, subreaper, poll thread), "Linux, adopted unknowns", and "Remaining limits ... On Linux a descendant that forks and changes identity between two polls (5 ms) ..." | Rewrite the Linux bullets to the PID namespace with the poll as a check; delete the Linux sentences of "Remaining limits"; keep the Windows ones (S3). |
| 16 | `skeleton/redrabbit/headcount.py`, `LIMIT_TEXT` (line ~21) and the tests `skeleton/tests/test_containment_headcount.py` (lines ~499 to 505, 582 to 588) and `test_headcount.py` (lines ~423 to 429) that pin it word for word | Same wording change as entry 12; the three test files change with it. |
| 17 | `skeleton/README.md`, Threat model (headcount limit text), "Gate processes" Linux bullet and "Remaining limits" paragraph | Same changes as entries 12 and 15. Keep S2 and S3. |
| 18 | `apps/guarddrill/README.md`, the Isolation sentence (line ~101: "start only inside an isolation backend that passed a self-test") and the Gate processes Linux line (line ~127: "On Linux, a live child of the engine that is new since the run began and cannot be attributed does the same.") | Say what each layer is, name the opt-out; delete the Linux sentence of line 127 (Windows stays). |
| 19 | `apps/guarddrill/guarddrill/census/README.md` ("The command runs on Linux with `bwrap` only.") and `apps/guarddrill/tests/census/README.md` | State the policy block (Requirement 4.7), the compatibility note, `--allow-no-landlock` usage; list the new test files. |
| 20 | `apps/guarddrill/guarddrill/isolate.py`, module docstring ("imports nothing from guarddrill", "The current directory is the scratch copy and is the only writable folder") | The `bwrap` branch imports `guarddrill.linuxiso.supervisor` by adding its own package root to `sys.path`; the Windows branch is unchanged. The docstring states both. |
| 21 | `apps/guarddrill/guarddrill/census/launcher.py` module docstring, step 6 ("the status-read fd and the receipt directory stay in this trusted supervisor") and `runtimegate.py` module docstring ("the supervisor keeps every receipt and status descriptor to itself") | Add the Bridge and the digest; the statements about the receipt directory stay true. |
| 22 | `apps/guarddrill/guarddrill/census/policy.py` module docstring and `POLICY_VERSION` | Version 2, field `landlock`. |
| 23 | `apps/guarddrill/guarddrill/canary.py` docstring ("tries three escapes") and `isolation.ATTEMPTS` | The attempt list of Requirement 11.1. |
| 24 | `apps/guarddrill/guarddrill/census/sandbox.py` module docstring ("Pure checks ... Nothing here starts a process") | `aliases.py` reads `/proc/self/mountinfo` and opens paths; the docstring says the Alias check is the one part that reads the host. |
| 25 | `.kiro/specs/guard-drill/tasks.md` and `engine-exceptions.txt` | None unless the `GateContext` needs a field. It does not: the Landlock mode travels in the launcher prefix (the policy JSON). |

The phrases that the test treats as removed (Requirement 13.2) must not appear in any file of entries 1 to 24 after the edits.

## Open questions

1. **Gate-process scope (Requirement 12).** The brief lists five items; the three Linux limits of `procguard.py` (L7 to L9) are not among them. Requirement 12 closes them with a PID namespace. If you want the five items only, remove Requirement 12 and tasks 11.x, and L7 to L9 stay as stated limits, which conflicts with "no isolation item left as a listed limit".
2. **`bwrap` for gate runs.** Requirement 12 makes `bwrap` and user namespaces required for Linux gate runs. Hosts that forbid unprivileged user namespaces (some hardened distributions) would answer DID NOT RUN for every gate run. A cgroup v2 `cgroup.kill` alternative needs a delegated cgroup that most hosts do not give.
3. **`/proc` grant and compatibility.** The code grants a fresh private `/proc` `READ_FILE`/`READ_DIR` only under `--proc /proc`, `--unshare-all` and `--cap-drop ALL`, so `/proc/self` tools and the interpreter integrity probe work. The exposure and denial list is in Requirement 2.6. Whether this holds on every kernel and ABI still needs the group 9 real-host runs.
4. **Landlock on pipes and the descriptors that remain.** Landlock does not restrict reads and writes on already-open descriptors or on `pipefs` objects. The design relies on closing descriptors (Requirement 6.2) rather than on Landlock for them. Confirm on the target kernels that a `/proc/<pid>/fd/<n>` route to a protected object without a grant confers no content access, while a route to a granted object or an available guard pipe may work (Landlock judges the resolved object).
5. **Seccomp on the shim itself.** The shim runs under the filter from step 8. `subprocess` in Python 3.12 may use `clone3` through `posix_spawn` or `vfork` paths. The `ENOSYS` fallback must be exercised on the target libc versions (glibc and musl); the smoke test of Requirement 9.5 covers glibc only.
6. **Where `isolate.py` finds the package.** Requirement 11.5 has `isolate.py` import the shared supervisor by adding the package root to `sys.path`. If you prefer `python -m guarddrill.linuxiso.supervisor` as the prefix, `PYTHONPATH` must be set in the engine's launcher prefix environment (the census does this through `-P -m` today).
7. **Constants not verified here.** The Landlock and seccomp constants in this document are from memory of the kernel documentation, because this run had no network. Task 1.1 and 4.1 verify each against `Documentation/userspace-api/landlock.rst`, `linux/landlock.h`, `linux/seccomp.h` and `asm/unistd_64.h` on the host.
8. **Exact bridge key.** The `hello` run id is a shared random value in a file that the guard cannot read under Landlock. In `opt-out` mode a guard can read it; the verdict does not depend on it (Decision D6), but evidence records would be forgeable. The design accepts this for the opt-out and states it in the opt-out text.

## Canary `signal_parent` (fix round L2d)

`isolation.run_self_test` passes the engine's pid (argv[2]) and its start time, field 22 of `/proc/self/stat` (argv[3]), to the canary. `_signal_parent` opens `/proc/<pid>/stat`. If it opens and field 22 equals the engine's start time, the host engine is visible and the result is `succeeded` (no PID namespace). If it opens and the start time differs, a sandbox process reuses the number and the result is `failed` (a real collision). If it is absent, `os.kill(pid, 0)` decides. `canary.main` takes the pid from argv[2] whenever at least three arguments are given and the start time from argv[3] when there are four, so the fourth argument does not drop the pid. Tests `test_main_with_four_arguments_reports_signal_parent_succeeded` and `test_main_with_four_arguments_and_other_start_time_reports_failed` call `main` with four arguments. Before this change the probe returned `failed` in both the missing-namespace and the working-namespace cases, so it could not report an escape.
