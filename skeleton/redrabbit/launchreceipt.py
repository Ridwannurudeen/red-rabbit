"""Completion receipts from an isolation launcher (``GateContext.launcher_prefix``).

When a hook gate runs a command behind a launcher prefix, ``run_contained`` can only confirm
that the launcher started. The launcher's exit status mixes its own setup refusals (Guard
Drill's ``isolate.py`` exits 125) with the inner command's own status, so the gate needs
trusted evidence that the inner command ran to its end before it classifies that status.

The gate makes a fresh private folder outside every scratch copy and passes two variables to
the launcher: ``RR_LAUNCH_RECEIPT`` (a file path in that folder) and ``RR_LAUNCH_NONCE`` (a
random hex string). A launcher that ran the inner command to its end writes exactly one line
to that path::

    rr-launch-receipt <nonce> exit <N>

where ``N`` is the exit status the launcher returns. Launchers keep both variables out of the
inner command's environment, and the folder is outside what the inner command can reach. The
gate trusts the status only when the file holds exactly that line with its nonce and with the
status it observed. This module defines the protocol; the launchers implement the writing side
on their own (they import nothing of ``redrabbit``).
"""

from __future__ import annotations

import hmac
import re
import secrets
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

__all__ = ["RECEIPT_ENV", "NONCE_ENV", "LaunchReceipt", "launch_receipt"]

RECEIPT_ENV = "RR_LAUNCH_RECEIPT"
NONCE_ENV = "RR_LAUNCH_NONCE"
RECEIPT_NAME = "completed"
_LINE = re.compile(r"rr-launch-receipt ([0-9a-f]{32}) exit (0|[1-9][0-9]{0,9})\n")
_LIMIT = 256


class LaunchReceipt:
    """One expected receipt: the variables for the launcher and the check of what it wrote."""

    def __init__(self, folder: Path) -> None:
        self.path = Path(folder) / RECEIPT_NAME
        self.nonce = secrets.token_hex(16)

    def env(self) -> dict[str, str]:
        """The variables that tell the launcher where to write and which nonce to write."""
        return {RECEIPT_ENV: str(self.path), NONCE_ENV: self.nonce}

    def confirms(self, returncode: int) -> bool:
        """True only when the receipt is exactly one line with this nonce and ``returncode``."""
        try:
            with open(self.path, encoding="utf-8", errors="strict", newline="") as handle:
                text = handle.read(_LIMIT + 1)
        except (OSError, UnicodeDecodeError):
            return False
        match = _LINE.fullmatch(text)
        if match is None or not hmac.compare_digest(match.group(1), self.nonce):
            return False
        return int(match.group(2)) == returncode


@contextmanager
def launch_receipt() -> Iterator[LaunchReceipt]:
    """A receipt in a fresh private folder under the system temp folder, removed afterwards."""
    folder = Path(tempfile.mkdtemp(prefix="rr-launch-"))
    try:
        yield LaunchReceipt(folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
