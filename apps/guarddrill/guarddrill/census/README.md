# guarddrill.census

The census drills the Kiro guards of a pinned list of public repositories with
Guard Drill and publishes only anonymous aggregate counts: how often a
forbidden action is HELD, LET THROUGH, NOT DECIDED or DID NOT RUN, by failure
class. It names nobody. The run is offline except for the clone step. It needs
no Kiro login, starts no `kiro-cli` and costs no credits.

The normative source is `.kiro/specs/census/requirements.md`.

## Usage

```
python -m guarddrill.census --list <census.json> --work <folder> --out <folder> [--only <label>]...
```

- `--list`: the private Census_List (one entry per repository, pinned by sha).
- `--work`: the Work_Folder. It must be an empty mount point of a size-limited
  filesystem (at most 256 MiB) outside any git working tree.
- `--out`: the Private_Folder. It holds the Census_Record, Guard_Records,
  Maintainer_Notes, the Salt and the `published/` folder.
- `--only`: optional, repeatable. Selects Labels such as `C03`. Labels never
  change when a subset is selected.

The command runs on Linux with `bwrap` only. It refuses to start elsewhere.

## Landlock policy

The sandbox applies Landlock, a seccomp filter and a data-only bridge inside `bwrap`. The
launcher prints the exact policy with `--print-policy` (no process started). It is held here
word for word (`test_census_isolation_docs.py::test_readme_policy_block_equals_the_printed_policy`):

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

`--allow-no-landlock` is the one opt-out. It is honoured only on a kernel without Landlock
(ABI 0); on a kernel with Landlock it is ignored with a stderr line and the layer is applied.
An opt-out run is recorded in the Guard_Record, the Census_Record and the published table
(`landlock: not applied (opt-out, kernel without landlock)`), and it is not fully isolated:
without Landlock the file-system, TCP and scope rules are not enforced, only the namespaces
and the seccomp filter.

Compatibility: Landlock judges the resolved object, so a proc or fd route to an allowed
object works while a route to a protected object stays denied; `stat()` and
`inotify_add_watch()` may succeed on visible objects whose contents cannot be read. The full
policy, the Bridge, the Receiver table, the seccomp denial list and the opt-out are in
`apps/guarddrill/guarddrill/linuxiso/README.md`, each with the test that proves it.

The isolation test files are `test_census_landlock.py`, `test_census_landlock_real.py`,
`test_census_bridge.py`, `test_census_bridge_real.py`, `test_prop_bridge.py`,
`test_census_aliases.py`, `test_census_aliases_real.py`, `test_census_receivers.py`,
`test_census_receivers_real.py`, `test_census_seccomp.py`, `test_census_seccomp_real.py`,
`test_census_guest.py` and `test_census_isolation_docs.py`.

## Privacy rules

- The Census_List and the Census_Record hold URLs and shas. They stay in the
  Private_Folder and are never committed.
- Only `published/census-published.json` and `published/census-table.txt` may
  be copied into the repository, by hand, after review. They hold Labels,
  counts, aggregates and salted Commitments, and no name, URL or sha.
- Private identifiers (guard file path, Rule_Id, Case_Id, Case_Family, exit
  code) appear only in the Census_Record and in Maintainer_Notes.
- Every Clone is deleted after its drill.

## Driver steps

1. Prepare the census list outside the repository, with each entry pinned to a
   40-character sha and `current_kiroween_2026` set to `false`.
2. Review every entry whose licence is `none` or not a Copying_Licence.
3. Mount a size-limited filesystem at the Work_Folder, using an interpreter
   installed outside the home folder.
4. Run the command above, then `python -m guarddrill.census.verify`.
5. Review `published/` and copy it into the repository by hand.
6. Supply the Kiroween 2026 terms (line 5 of `census-notes.md`) for
   `CENSUS_KIROWEEN_TERMS` in `__init__.py`. The constant is empty until then.

The package ships its own entry point. It adds no subcommand to
`python -m guarddrill`.
