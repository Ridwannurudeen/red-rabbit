"""Fix round 1 of the Linux isolation rewrite, the Landlock module (Requirement 18, 18.10).

Additions only: no existing test file was changed. Tests that start a process or use
``memfd`` run on Linux only.
"""

from __future__ import annotations

import pytest

from guarddrill.linuxiso import landlock


@pytest.mark.parametrize("bad", [["a"], {"a": 1}, {"a"}, 7, None, b"/a", ("/a",)])
@pytest.mark.parametrize("where", ["read", "scratch", "read-validated", "scratch-validated"])
def test_a_path_that_is_not_a_string_is_a_landlock_error(where, bad):
    """18.10 and 17.6: the type is checked before the path meets a set."""
    kwargs = {}
    read, scratch = [], []
    if where.startswith("read"):
        read = [bad]
    else:
        scratch = [bad]
    if where.endswith("validated"):
        kwargs["validated"] = ["/a"]
    with pytest.raises(landlock.LandlockError):
        landlock.build_rules(read, scratch, {}, 3, **kwargs)


@pytest.mark.parametrize("bad", [7, None, b"/dev/null", ("/dev/null",)])
def test_a_device_path_that_is_not_a_string_is_a_landlock_error(bad):
    with pytest.raises(landlock.LandlockError):
        landlock.build_rules(["/usr"], [], {bad: frozenset({"READ_FILE"})}, 3)
