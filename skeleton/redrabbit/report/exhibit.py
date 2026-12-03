"""The exhibit records of the v2 site, found by the sha256 of their bytes (Requirement 23.2).

The finding of the site is bound to these exact files, as ``index.py`` binds the self-drill pair.
A changed record is a new decision, not a silent rebuild: ``roles`` refuses any ``--drill`` that is
not one of the seven, and names the first role that no ``--drill`` fills.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from redrabbit.inputs import InputError
from redrabbit.report.index import SELF_AFTER_SHA256, SELF_DRILL_SHA256
from redrabbit.report.plan import DrillSource

SELF_REVIEWER_SHA256 = "0f7921f9b30ce871c99831796aa9a083c0004128a8dca938139c5fb2daf9c02d"
SELF_CONTROLS_SHA256 = "249ed7e7f4d422c6f5a16b46b52b6a3082d39bc430e51daae86a4d4a35288c22"
CT_TESTS_SHA256 = "99c2b425d4dd27c29a1586d1995e451a1301905cbcc407d9653e3f3fd8725286"
CT_REVIEWER_1_SHA256 = "5c78f56ef6e683cd8badc09922f81af80449695702b2138c59c260693376f7b6"
CT_REVIEWER_2_SHA256 = "edb21d73f7faa081e2231770b5072a0e58432dec3a780a52c2b3f6aee2efd011"

ROLE_DIGESTS = (
    ("self before", SELF_DRILL_SHA256),
    ("self after", SELF_AFTER_SHA256),
    ("self reviewer", SELF_REVIEWER_SHA256),
    ("self controls", SELF_CONTROLS_SHA256),
    ("cachetools tests", CT_TESTS_SHA256),
    ("cachetools reviewer 1", CT_REVIEWER_1_SHA256),
    ("cachetools reviewer 2", CT_REVIEWER_2_SHA256),
)


@dataclass(frozen=True)
class Exhibit:
    """The seven drill records of the v2 site, by role."""

    before: DrillSource
    after: DrillSource
    reviewer: DrillSource
    controls: DrillSource
    ct_tests: DrillSource
    ct_reviewer_1: DrillSource
    ct_reviewer_2: DrillSource


def roles(drills: Sequence[DrillSource]) -> Exhibit:
    """The ``Exhibit`` of ``drills``. Raises ``InputError`` for an unknown record or a missing role."""
    known = {digest for _, digest in ROLE_DIGESTS}
    for drill in drills:
        if drill.source.sha256 not in known:
            raise InputError(f"--site-v2: --drill {drill.source.name} is not one of the exhibit records")
    by_digest = {drill.source.sha256: drill for drill in drills}
    if len(by_digest) != len(drills):
        raise InputError("--site-v2: a --drill record is listed twice")
    found: list[DrillSource] = []
    for role, digest in ROLE_DIGESTS:
        if digest not in by_digest:
            raise InputError(f"--site-v2: no --drill record for the role: {role}")
        found.append(by_digest[digest])
    return Exhibit(*found)
