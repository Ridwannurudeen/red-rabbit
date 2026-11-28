"""Linux isolation layers for the Guard Drill sandbox.

The package holds the code that runs inside a ``bwrap`` sandbox (``landlock``, ``seccomp``,
``bridge`` and ``guest``, which import nothing from ``guarddrill``) and the code that runs
outside it (``supervisor``, ``aliases``, ``receivers``). Standard library only. The layers
and the tests that prove each are listed in ``README.md``.

The constants below are shared by the bridge, the guest shim and the supervisor. They are
copied as literals into ``bridge.py`` (which runs from ``--ro-bind-data`` and cannot import
this package), and ``tests/census/test_census_bridge.py`` pins the two copies together.
"""

from __future__ import annotations

MAX_RECORD_BYTES = 65536
MAX_CHUNK = 32768
GUARD_OUTPUT_CAP = 1_048_576  # per stream
MAX_OUTPUT_RECORDS = 8192  # both streams, including truncation records
MAX_BRIDGE_BYTES = (2 * 4 * ((GUARD_OUTPUT_CAP + 2) // 3)
                    + MAX_OUTPUT_RECORDS * 256 + 8 * (MAX_RECORD_BYTES + 4))
MAX_PAYLOAD_BYTES = 1_048_576
REASON_LIMIT = 300

# The package directory name that holds the modules the supervisor binds into the sandbox.
SANDBOX_MODULES = ("landlock.py", "seccomp.py", "bridge.py", "guest.py")
