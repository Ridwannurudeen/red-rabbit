"""Fix round 3 of the Linux isolation rewrite, the supervisor (Requirement 20.2).

Addition only: no existing test file was changed.
"""

from __future__ import annotations

import base64

from guarddrill.linuxiso import supervisor


class FalsySink:
    """A binary sink whose truth value is false, as a custom stream may have."""

    def __init__(self) -> None:
        self.data = b""
        self.flushes = 0

    def __bool__(self) -> bool:
        return False

    def write(self, data: bytes) -> None:
        self.data += data

    def flush(self) -> None:
        self.flushes += 1


def test_replay_flushes_a_sink_whose_truth_value_is_false_once():
    out, err = FalsySink(), FalsySink()
    records = [
        {"stream": "stdout", "b64": base64.b64encode(b"o").decode("ascii")},
        {"stream": "stderr", "b64": base64.b64encode(b"e").decode("ascii")},
    ]
    supervisor.replay(records, out, err)
    assert (out.data, err.data) == (b"o", b"e")
    assert (out.flushes, err.flushes) == (1, 1)
