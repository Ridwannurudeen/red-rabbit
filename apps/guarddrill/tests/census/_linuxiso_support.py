"""Shared support of the linux-isolation tests.

Pure helpers (a fake ``syscall``, a fake ``prctl``, fixture ``mountinfo`` text) work on any
host. The real helpers run the plain ``bwrap`` backend (``isolate.py``), which goes through the
shared supervisor, the guest shim, Landlock, seccomp and the Bridge. A test that needs the
real sandbox skips only where the host is not Linux (reason ``landlock needs Linux`` or
``bwrap not available``). On a Linux host with ``bwrap`` it fails when the feature is missing.
Throwaway folders live under the system temp directory or ``/var/tmp``, never in the repository.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path

import pytest

from guarddrill import isolate
from guarddrill.census import policy as policy_mod, receipt as receipt_mod
from guarddrill.linuxiso import landlock

IS_LINUX = sys.platform == "linux"
ISOLATE = str(Path(isolate.__file__).resolve())
SANDBOX_PARENT = "/var/tmp"  # the sandbox's own /tmp is private, so scratch folders live here

FD_SCAN = r'''
import errno, os, resource
def open_extra_fds():
    limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    if limit == resource.RLIM_INFINITY:
        raise RuntimeError('cannot scan an unlimited descriptor range')
    found = []
    for fd in range(3, limit):
        try:
            os.fstat(fd)
        except OSError as error:
            if error.errno != errno.EBADF:
                raise
        else:
            found.append(fd)
    return found
'''


# ---------------------------------------------------------------- pure fakes


class FakeSyscall:
    """A ``syscall(number, *args)`` that reports a chosen Landlock ABI and records its calls."""

    def __init__(self, abi: int = 6, *, fail_on: dict[int, int] | None = None) -> None:
        self.abi = abi
        self.fail_on = fail_on or {}
        self.calls: list[tuple] = []
        self.attrs: list = []

    def __call__(self, number, *args):
        self.calls.append((number, args))
        if number in self.fail_on:
            return -self.fail_on[number]
        if number == landlock.SYS_CREATE:
            attr, size, flags = args
            if flags == landlock.CREATE_RULESET_VERSION:
                return self.abi if self.abi > 0 else -38
            self.attrs.append((int(attr.handled_access_fs), int(attr.handled_access_net),
                               int(attr.scoped), size))
            return 100
        if number == landlock.SYS_ADD_RULE:
            return 0
        if number == landlock.SYS_RESTRICT:
            return 0
        return -38

    def numbers(self) -> list[int]:
        return [n for n, _ in self.calls]


class FakePrctl:
    def __init__(self, fail_option: int | None = None) -> None:
        self.calls: list[tuple] = []
        self.fail_option = fail_option

    def __call__(self, option, a2=0, a3=0, a4=0, a5=0):
        self.calls.append((option, a2))
        return -1 if option == self.fail_option else 0


MOUNTINFO_BIND = (
    "20 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw\n"
    "40 20 8:1 /home/user/secret /mnt/alias rw,relatime shared:1 - ext4 /dev/sda1 rw\n"
    "41 20 0:30 / /proc rw,nosuid shared:5 - proc proc rw\n"
)
MOUNTINFO_OVERLAY = (
    "20 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw\n"
    "50 20 0:40 / /merged rw,relatime - overlay overlay "
    "rw,lowerdir=/lower1:/home/user/secret,upperdir=/up,workdir=/work\n"
)


# ---------------------------------------------------------------- real sandbox


def require_bwrap() -> None:
    if not IS_LINUX:
        pytest.skip("landlock needs Linux")
    if shutil.which("bwrap") is None:
        pytest.skip("bwrap not available")


def require_landlock() -> int:
    """The ABI of this kernel. Fails (never skips) on a Linux host with bwrap and no Landlock."""
    require_bwrap()
    abi = landlock.detect_abi()
    if abi == 0:
        pytest.fail("landlock unavailable on this kernel")
    return abi


@dataclass
class Result:
    rc: int
    out: str
    err: str

    def lines(self) -> list[dict]:
        found = []
        for line in self.out.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    found.append(json.loads(line))
                except ValueError:
                    pass
        return found

    def report(self) -> dict:
        merged: dict = {}
        for item in self.lines():
            merged.update(item)
        return merged


def scratch_dir(prefix: str = "rr-lane-") -> Path:
    parent = SANDBOX_PARENT if os.path.isdir(SANDBOX_PARENT) else tempfile.gettempdir()
    return Path(tempfile.mkdtemp(prefix=prefix, dir=parent))


def run_guard(argv: list[str], cwd: Path, *, payload: bytes = b"", timeout: int = 90,
              extra_env: dict[str, str] | None = None, inherited_fds=()) -> Result:
    """Run ``argv`` through ``isolate.py --backend bwrap`` (shim, Landlock, seccomp, Bridge)."""
    env = {k: v for k, v in os.environ.items()}
    if extra_env:
        env.update(extra_env)
    command = [sys.executable, "-B", ISOLATE, "--backend", "bwrap", "--", *argv]
    done = subprocess.run(command, cwd=str(cwd), input=payload, capture_output=True, env=env,
                          timeout=timeout, pass_fds=tuple(inherited_fds))
    return Result(done.returncode, done.stdout.decode("utf-8", "replace"),
                  done.stderr.decode("utf-8", "replace"))


def run_python(code: str, cwd: Path, **kwargs) -> Result:
    """Write ``code`` into the scratch folder and run it as the guard command."""
    (cwd / "target.py").write_text(textwrap.dedent(code), encoding="utf-8")
    return run_guard([sys.executable, "-B", "target.py"], cwd, **kwargs)


@dataclass
class CensusResult(Result):
    completion: receipt_mod.Receipt | None = None


def run_census(argv: list[str], cwd: Path, *, policy, env: dict[str, str],
               payload: bytes = b"", timeout: int = 90) -> CensusResult:
    with tempfile.TemporaryDirectory(prefix="rr-receipt-", dir=policy.home) as directory:
        nonce = receipt_mod.make_nonce()
        identity = receipt_mod.make_identity("fix2", policy.label)
        digest = receipt_mod.policy_digest(policy.to_json())
        prefix = policy_mod.argv_prefix_with_receipt(
            policy, "/usr/bin/python3", Path(directory), nonce, identity)
        done = subprocess.run([*prefix, *argv], cwd=cwd, env=env, input=payload,
                              capture_output=True, timeout=timeout)
        completion = receipt_mod.read_completed(directory, nonce, digest, identity,
                                                require_bridge=True)
    return CensusResult(done.returncode, done.stdout.decode("utf-8", "replace"),
                        done.stderr.decode("utf-8", "replace"), completion)


def remove(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


DRIVER = """
import json, os, sys
sys.path.insert(0, os.environ["RR_ROOT"])
from guarddrill import isolate
from guarddrill.linuxiso import supervisor

if os.environ.get("RR_PATCH") == "deadline":
    supervisor.RUN_TIMEOUT = 0.5

if os.environ.get("RR_PATCH") == "unvalidated":
    real = supervisor.rules_from_options

    def unvalidated(options):
        rules = real(options)
        rules["validated"] = []
        return rules

    supervisor.rules_from_options = unvalidated

if os.environ.get("RR_PATCH") == "badseccomp":
    real_modules = supervisor.verified_modules

    def bad_modules(directory=supervisor.PACKAGE_DIR, digests=None):
        modules = real_modules(directory, digests)
        modules["seccomp.py"] += b"\\ndef build_program(arch):\\n    return bytes(8)\\n"
        return modules

    supervisor.verified_modules = bad_modules

if os.environ.get("RR_PATCH") == "wrongrun":
    real_fd = supervisor.make_data_fd

    def wrong_run(content):
        if len(content) == 32 and all(c in b"0123456789abcdef" for c in content):
            content = b"f" * 32
        return real_fd(content)

    supervisor.make_data_fd = wrong_run


def keep(records):
    with open(os.environ["RR_RECORDS"], "w", encoding="utf-8") as handle:
        handle.write(json.dumps(records))


code = isolate.run_bwrap(json.loads(os.environ["RR_COMMAND"]), mode=os.environ["RR_MODE"],
                         withhold=tuple(x for x in os.environ["RR_WITHHOLD"].split(",") if x),
                         on_records=keep)
sys.stdout.flush()
sys.stderr.flush()
os._exit(code)
"""


@dataclass
class Supervised(Result):
    records: list[dict] | None = None

    def of_kind(self, kind: str) -> dict:
        return next(r for r in (self.records or []) if r["kind"] == kind)


def run_supervised(argv: list[str], cwd: Path, *, mode: str = "required",
                   withhold: tuple[str, ...] = (), patch: str = "", payload: bytes = b"",
                   timeout: int = 90) -> Supervised:
    """Like ``run_guard`` but through ``isolate.run_bwrap`` so the test can pick the mode, the
    withheld features and read the validated Bridge records."""
    records_file = cwd.parent / (cwd.name + ".records.json")
    env = {k: v for k, v in os.environ.items()}
    env.update({"RR_ROOT": str(Path(isolate.__file__).resolve().parent.parent),
                "RR_COMMAND": json.dumps(argv), "RR_MODE": mode, "RR_PATCH": patch,
                "RR_WITHHOLD": ",".join(withhold), "RR_RECORDS": str(records_file)})
    done = subprocess.run([sys.executable, "-B", "-c", DRIVER], cwd=str(cwd), input=payload,
                          capture_output=True, env=env, timeout=timeout)
    records = None
    if records_file.exists():
        records = json.loads(records_file.read_text(encoding="utf-8"))
        records_file.unlink()
    return Supervised(done.returncode, done.stdout.decode("utf-8", "replace"),
                      done.stderr.decode("utf-8", "replace"), records)
