"""Suite-wide Hypothesis profile.

Two copies of the suite can run at once and contained runs take turns through a
machine-wide lock, so input generation may be slow without anything being wrong.
The profile suppresses the timing and size health checks and removes the deadline.
It leaves max_examples alone. Tests with their own @settings keep their own values.
"""

from __future__ import annotations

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