"""The public fixture profile of the Redaction check, version ``public-fixture-1``.

Every value here is public or made up for the demonstration: tracked paths and identifiers of this repository,
digests that the repository's records publish, labels of the form the site generates, and *synthetic* login
names, private values and private folders. Nothing is read from the machine that runs the check: no user name,
no home folder, no environment variable, no sidecar file and no git command. The profile is data. The functions
below only build the two engines' own records from it and verify the fixed word lists they depend on.

A change to any value changes ``fingerprint()``. The tests pin the fingerprint, so a change needs a new
``VERSION`` and a new pin in the same commit; the answer of the service says which profile it used.
"""

from __future__ import annotations

import hashlib
import json

VERSION = "public-fixture-1"
FINGERPRINT = "645c7add02de30fd7ce3f13be36e6e45472642017b3134586bc1a13285345bb0"

# Public tracked paths of this repository (the Tracked_List of the site profile; the Graveyard Shift paths).
TRACKED = (
    "README.md",
    "LICENSE",
    "skeleton/redrabbit/report/redact.py",
    "skeleton/redrabbit/report/scan.py",
    "skeleton/redrabbit/report/allow.py",
    "skeleton/redrabbit/parser.py",
    "crew-app/graveyard-shift/graveyard_shift/scrub.py",
    "crew-app/graveyard-shift/graveyard_shift/verify.py",
    "apps/line/README.md",
    "apps/guarddrill/README.md",
    ".kiro/specs/live-redaction-check/requirements.md",
)
# Python names of those sources (the Identifier_Set of the site profile; the names of the Shift profile).
IDENTIFIERS = (
    "redact", "scrub", "one_line", "check_text", "violations", "Privacy", "Allow", "parse_requirements",
    "default_allow", "scrub_names", "has_address", "credit_word",
)
# Made-up Login_Names. They are denied everywhere, also inside a tracked path.
LOGINS = ("fixtureuser", "demouser")
# Made-up Known_Private_Values: a folder, a token and a mail address that do not exist.
PRIVATE_VALUES = ("d:/fixture/private/work", "fixture-private-value", "private.person@fixture.invalid")
# Digests that the repository's records publish (a commit, its 12-character prefix) and one made-up sha256.
DIGESTS = (
    "128efa09002081be7530b7b0b17b8cbd270c9e2c",
    "128efa090020",
    "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
)
LABELS = ("R01", "R02", "R03")
# Graveyard Shift: the deny atoms of the made-up user (a leading "~" marks a soft atom, an ordinary word that is
# also the name of a private folder), the made-up private strings, and the made-up output folder that the
# stored-report path adds as private (``runner._clean_read``).
SHIFT_DENY = ("fixtureuser", "demouser", "~workbench", "fixtureprivate")
SHIFT_PRIVATE = ("d:/fixture/private/work", "fixture-private-value")
SHIFT_OUT_DIR = "d:/fixture/private/out"
SHIFT_WORDS = ("rabbit", "gate", "claim", "drill")


def fingerprint() -> str:
    """The sha256 of the canonical JSON of every value of the profile and its version."""
    data = {
        "version": VERSION, "tracked": TRACKED, "identifiers": IDENTIFIERS, "logins": LOGINS,
        "private_values": PRIVATE_VALUES, "digests": DIGESTS, "labels": LABELS, "shift_deny": SHIFT_DENY,
        "shift_private": SHIFT_PRIVATE, "shift_out_dir": SHIFT_OUT_DIR, "shift_words": SHIFT_WORDS,
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def site_privacy():
    """The ``Privacy`` record of the site profile."""
    from redrabbit.report.allow import Privacy

    return Privacy(
        tracked=frozenset(TRACKED), identifiers=frozenset(IDENTIFIERS), logins=frozenset(LOGINS),
        private_values=PRIVATE_VALUES, digests=frozenset(DIGESTS), labels=frozenset(LABELS),
    )


def shift_allow():
    """The ``Allow`` of the Graveyard Shift profiles (a claim and a stored report)."""
    from graveyard_shift.allow import Allow

    return Allow(names=IDENTIFIERS, paths=TRACKED, words=SHIFT_WORDS, deny=SHIFT_DENY, private=SHIFT_PRIVATE)


def shift_report_allow():
    """``shift_allow`` as ``runner._clean_read`` extends it with the folder of the stored reports."""
    return shift_allow().extended(private=(SHIFT_OUT_DIR,))


def verify(profile: str | None = None) -> list[str]:
    """Why the profile cannot be used, as fixed names; empty when it can. ``profile`` limits the lists that are
    loaded to the ones that profile reads (all of them when it is None).

    A missing word list leaves the engines' own sets empty and they would then withhold nearly everything, or, for
    the generator vocabulary, raise. Either would make "exact" untrue, so the service refuses input instead.
    """
    problems: list[str] = []
    if fingerprint() != FINGERPRINT:
        problems.append("fingerprint")
    site = profile in (None, "site-report")
    shift = profile in (None, "shift-text", "shift-claim")
    try:
        if shift:
            from graveyard_shift.words import WORDS, is_word

            if len(WORDS) < 1000 or not all(is_word(w) for w in ("private", "withheld", "claims")):
                problems.append("shift word list")
        if site:
            from redrabbit.report import generator
            from redrabbit.report.allow import _LOWER_BASE

            atoms = generator.atoms()
            if len(atoms) < 200 or not {"privacy", "path", "email", "credits", "redacted"} <= atoms:
                problems.append("site vocabulary")
            if len(_LOWER_BASE) < 1000 or "hello" not in _LOWER_BASE:
                problems.append("site word list")
    except Exception:  # noqa: BLE001 - an unreadable list is one fixed answer
        problems.append("word lists")
    return problems