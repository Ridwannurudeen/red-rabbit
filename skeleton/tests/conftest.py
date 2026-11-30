"""Suite-wide Hypothesis profile.

Two copies of the suite can run at once and contained runs take turns through a
machine-wide lock, so input generation may be slow without anything being wrong.
The profile suppresses the timing and size health checks and removes the deadline.
It leaves max_examples alone. Tests with their own @settings keep their own values.

Every test also runs with a scratch home folder, so no containment install writes
its integrity record into the real one.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

settings.register_profile(
    "redrabbit",
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.data_too_large,
        HealthCheck.filter_too_much,
    ],
    deadline=None,
)
settings.load_profile("redrabbit")


# ---------------------------------------------------------------------------
# The report tests that are about structure (pages, cells, folders, commands) run under an open
# Privacy_Record: every atom passes unless it is a Login_Name, and every relative path is tracked.
# Absolute paths, e-mail addresses, credit figures and Login_Names are still private there.
# The tests that are about the allowlist itself (test_report_redact.py, test_report_allowlist.py,
# test_report_round6.py, test_report_privacy.py) set an explicit record with ``using`` or pass it
# to ``redact``, so what they show is what the allowlist does and not what this record opens.
# ---------------------------------------------------------------------------

import dataclasses

from redrabbit.report import allow


class _AnyRelativePath(frozenset):
    """A set that holds every relative path: no leading ``/`` or ``~``, no drive or scheme, no ``@``."""

    def __contains__(self, item: object) -> bool:
        if not isinstance(item, str) or not item or item[0] in "/~" or "@" in item:
            return False
        return ":" not in item.split("/", 1)[0]


@dataclasses.dataclass(frozen=True)
class OpenPrivacy(allow.Privacy):
    def __post_init__(self) -> None:
        object.__setattr__(self, "tracked", _AnyRelativePath())
        object.__setattr__(self, "logins", frozenset(a.lower() for a in self.logins))

    def allowed(self, atom: str) -> bool:
        return not self.is_login(atom)

    def scan_allowed(self, atom: str) -> bool:
        return not self.is_login(atom)


@pytest.fixture(autouse=True)
def _open_privacy_record():
    with allow.using(OpenPrivacy()):
        yield


@pytest.fixture(autouse=True, scope="session")
def _scratch_home(tmp_path_factory):
    """Point ``Path.home`` and the children's home variable at a scratch folder.

    Its git config includes the real one, so git behaves as before.
    """
    real = Path.home()
    home = tmp_path_factory.mktemp("home")
    includes = [path for path in (real / ".gitconfig", real / ".config" / "git" / "config") if path.is_file()]
    if includes:
        (home / ".gitconfig").write_text(
            "".join(f"[include]\n\tpath = {path.as_posix()}\n" for path in includes), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "home", classmethod(lambda cls: home))
        patch.setenv("HOME", str(home))
        patch.setenv("USERPROFILE", str(home))
        yield home
