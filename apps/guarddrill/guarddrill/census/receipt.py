"""Trusted launch receipts: the supervisor's out-of-band proof a guard command ran.

The core gates read a guard's exit code from the launcher's own exit code, but a Census
launcher refusal or a ``bwrap`` setup/exec failure surfaces as an exit code too, which the
core ``GitHookGate`` reads as CAUGHT (any non-zero) and the core ``HookReplayGate`` reads
as ESCAPED (anything but 2). Neither an exit code, nor stderr, nor the untrusted command's
stdout is trustworthy provenance. The receipt is the trusted channel: the Census gate
adapter creates a fresh receipt directory the untrusted command can never reach (it is not
a sandbox bind source and the launcher refuses to run if it were), the trusted supervisor
launcher writes a completion receipt there only after it has read ``bwrap``'s terminal
exit event and confirmed it equals the waited return code, and the adapter validates the
receipt before it lets any CAUGHT/ESCAPED stand.

The trust boundary is the inaccessible host directory plus descriptor closure. The nonce,
the policy digest and the gate/rabbit identity only correlate a receipt with its call and
catch a stale, replayed or mismatched one; they are not the boundary. Publication is
atomic and exclusive: the receipt is written to a private temporary file and linked into
place with ``os.link``, which fails if a completion already exists, so a receipt can be
published once and never replaced. Nothing here reads the environment or starts a process.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

RECEIPT_VERSION = 1
MAX_RECEIPT_BYTES = 4096
MAX_IDENTITY_BYTES = 256
MAX_REASON_BYTES = 300
_HEX64 = re.compile(r"[0-9a-f]{64}")
COMPLETED_NAME = "receipt.completed"
_TMP_NAME = "receipt.tmp"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)


class ReceiptError(Exception):
    """A receipt could not be written (the supervisor fails closed on this)."""


@dataclass(frozen=True)
class Receipt:
    status: str
    nonce: str
    policy_digest: str
    identity: str
    terminal_exit: int | None
    startup_seen: bool
    bridge_sha256: str | None = None


def make_nonce() -> str:
    import secrets

    return secrets.token_hex(16)


def policy_digest(policy_json: str) -> str:
    return hashlib.sha256(policy_json.encode("utf-8")).hexdigest()


def make_identity(gate: str, rabbit_id: str) -> str:
    """The per-call identity: the gate name and rabbit id, bounded."""
    text = "%s:%s" % (gate, rabbit_id)
    return text[:MAX_IDENTITY_BYTES]


def new_receipt_dir(base: Path | str) -> Path:
    """Create a fresh, owner-only receipt directory under ``base`` (adapter side).

    ``base`` must be a host directory outside every sandbox bind source (the Label home
    is such a place). The directory and its receipt never enter the sandbox, so the
    untrusted command has no path to read or forge them.
    """
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="rr-receipt-", dir=str(base)))
    if os.name == "posix":
        os.chmod(path, 0o700)
    return path


def publish(receipt_dir: Path | str, nonce: str, digest: str, identity: str, status: str,
            terminal_exit: int | None, startup_seen: bool, bridge_sha256: str | None = None,
            reason: str = "") -> None:
    """Write a bounded receipt and publish it atomically and exclusively (supervisor side).

    The temporary file is created with ``O_EXCL``/``O_NOFOLLOW`` and then linked onto the
    final name with ``os.link`` (which refuses to replace an existing receipt), so a reader
    sees either no completion or one whole, first-written receipt. Raises ``ReceiptError``
    on any problem; the supervisor then exits without a completion.
    """
    data = {
        "version": RECEIPT_VERSION,
        "status": status,
        "nonce": nonce,
        "policy_digest": digest,
        "identity": identity,
        "terminal_exit": terminal_exit,
        "startup_seen": bool(startup_seen),
        "bridge_sha256": bridge_sha256,
        "reason": reason[:MAX_REASON_BYTES],
    }
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ReceiptError("the receipt is larger than the bound")
    directory = str(receipt_dir)
    tmp = os.path.join(directory, _TMP_NAME)
    final = os.path.join(directory, COMPLETED_NAME)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
    try:
        fd = os.open(tmp, flags, 0o600)
    except OSError as error:
        raise ReceiptError("cannot create the receipt file: %s" % error) from None
    try:
        try:
            os.write(fd, raw)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(tmp, final)  # exclusive: raises FileExistsError if a receipt exists
        except OSError as error:
            raise ReceiptError("cannot publish the receipt: %s" % error) from None
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _directory_ok(path: str) -> bool:
    """The receipt directory is a real directory (not a link) owned by this user."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    if os.name == "posix":
        if info.st_uid != os.geteuid():
            return False
        if info.st_mode & 0o077:  # group/other access would let another user plant a receipt
            return False
    return True


def read_completed(receipt_dir: Path | str, expected_nonce: str, expected_digest: str,
                   expected_identity: str, require_bridge: bool = False) -> Receipt | None:
    """Read and strictly validate the completion receipt (adapter side).

    Returns the ``Receipt`` only for a regular, owner-owned, bounded, well-formed file in an
    owner-only directory, whose status is ``completed`` and whose nonce, policy digest and
    identity match this call, with a terminal exit recorded and the startup seen. Anything
    else (absent, a link, wrong owner, oversized, malformed, stale, replayed, wrong
    nonce/digest/identity) returns ``None``.
    """
    if not _directory_ok(str(receipt_dir)):
        return None
    path = os.path.join(str(receipt_dir), COMPLETED_NAME)
    flags = os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_nlink != 1):
            return None
        if info.st_size > MAX_RECEIPT_BYTES:
            return None
        raw = os.read(fd, MAX_RECEIPT_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > MAX_RECEIPT_BYTES:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("version") != RECEIPT_VERSION or data.get("status") != STATUS_COMPLETED:
        return None
    if data.get("nonce") != expected_nonce or data.get("policy_digest") != expected_digest:
        return None
    if data.get("identity") != expected_identity:
        return None
    terminal = data.get("terminal_exit")
    if not isinstance(terminal, int) or isinstance(terminal, bool):
        return None
    if data.get("startup_seen") is not True:
        return None
    bridge_digest = data.get("bridge_sha256")
    if bridge_digest is not None and (not isinstance(bridge_digest, str)
                                      or _HEX64.fullmatch(bridge_digest) is None):
        return None
    if require_bridge and bridge_digest is None:
        return None
    return Receipt(STATUS_COMPLETED, expected_nonce, expected_digest, expected_identity,
                   terminal, True, bridge_digest)


def read_failed_reason(receipt_dir: Path | str, expected_nonce: str, expected_digest: str,
                       expected_identity: str) -> str | None:
    """The reason a supervisor recorded when it refused a launch, or None.

    The receipt must pass the same checks as a completion (owner-only directory, regular
    file, bounded, nonce, policy digest and identity) and must have the status ``failed``.
    """
    if not _directory_ok(str(receipt_dir)):
        return None
    path = os.path.join(str(receipt_dir), COMPLETED_NAME)
    try:
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RECEIPT_BYTES:
            return None
        if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_nlink != 1):
            return None
        raw = os.read(fd, MAX_RECEIPT_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != RECEIPT_VERSION:
        return None
    if data.get("status") != STATUS_FAILED or data.get("nonce") != expected_nonce:
        return None
    if data.get("policy_digest") != expected_digest or data.get("identity") != expected_identity:
        return None
    reason = data.get("reason")
    return reason if isinstance(reason, str) and reason else None