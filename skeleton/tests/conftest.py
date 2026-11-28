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
