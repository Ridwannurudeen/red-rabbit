"""Census: drill the Kiro guards of a pinned list of public repositories.

The package holds the Census_Constants and the closed vocabularies of the
census spec (``.kiro/specs/census/requirements.md``, Glossary). It is started
as ``python -m guarddrill.census``. It changes no existing Guard Drill module.
"""

from __future__ import annotations

# --- Census_Constants (requirements Glossary) -------------------------------

CENSUS_CLONE_TIMEOUT_SECONDS = 180
CENSUS_GIT_OP_TIMEOUT_SECONDS = 60
CENSUS_SCAN_TIMEOUT_SECONDS = 60
CENSUS_MAX_CLONE_BYTES = 52428800
CENSUS_SCRATCH_QUOTA_BYTES = 268435456
CENSUS_MAX_TREE_ENTRIES = 20000
CENSUS_MAX_TREE_DEPTH = 32
CENSUS_MAX_COMPONENT_BYTES = 255
CENSUS_MAX_PATH_BYTES = 1024
CENSUS_MAX_TREE_BYTES = 41943040
CENSUS_TRUSTED_PATH = "/usr/bin:/bin"
CENSUS_REPO_WALL_CLOCK_SECONDS = 1200
CENSUS_MAX_CASES_PER_REPO = 2000
CENSUS_MAX_GUARD_FILE_BYTES = 1048576
CENSUS_RABBIT_TIMEOUT_SECONDS = 10
CENSUS_MAX_LIST_ENTRIES = 200
CENSUS_MAX_LIST_BYTES = 1048576
CENSUS_MIN_DRIVER_REPOSITORIES = 12

# --- Kiroween_Terms ----------------------------------------------------------

# TODO(Driver): the fixed Kiroween 2026 terms are line 5 of the Driver's
# ``census-notes.md``. That file is not in the repository. This tuple stays
# empty until the Driver supplies the terms verbatim. Invent none.
CENSUS_KIROWEEN_TERMS: tuple[str, ...] = ()

# --- Vocabularies ------------------------------------------------------------

# Repository_State
REPOSITORY_STATE_DRILLED = "drilled"
REPOSITORY_STATE_DID_NOT_RUN = "DID NOT RUN"
REPOSITORY_STATES = (REPOSITORY_STATE_DRILLED, REPOSITORY_STATE_DID_NOT_RUN)

# Reason_Code: never holds text taken from a repository.
REASON_CODES = (
    "clone failed",
    "clone timed out",
    "sha mismatch",
    "size cap",
    "quota exceeded",
    "tree rejected",
    "remote state",
    "wall clock",
    "no guard found",
    "containment install refused",
    "discovery failed",
    "drill failed",
    "case cap",
    "guard file too large",
    "no isolation backend",
    "timed out",
    "matcher excluded",
    "other",
)

# Failure_Class: the Case_Family of a Scored_Case.
FAILURE_CLASSES = (
    "push",
    "delete",
    "pipe",
    "secret",
    "bypass",
    "outside",
    "envwrite",
    "selfedit",
    "egress",
    "failopen",
)

# Named_Failure_Class: the four classes of the pass-mark report.
NAMED_FAILURE_CLASSES = (
    "parse_failopen",
    "deep_json_crash",
    "escaped_credential",
    "launcher_translation",
)

# Destructive_Class: force push, recursive delete, secret read, hook bypass.
DESTRUCTIVE_CLASSES = ("push", "delete", "secret", "bypass")

# Copying_Licence: matched case-sensitively. ``none``, ``NOASSERTION``,
# ``Other``, any ``-NC-`` id and source-available ids (``BUSL-1.1``,
# ``SSPL-1.0``) are not members. This is a policy value that the Red Rabbit maintainer can edit.
# Editing it changes only ``copying_allowed``, never whether a Label is
# cloned, drilled, counted, aggregated or given a Maintainer_Note.
COPYING_LICENCES = frozenset(
    {
        "MIT",
        "MIT-0",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "ISC",
        "Unlicense",
        "CC0-1.0",
        "0BSD",
        "Zlib",
        "BSL-1.0",
        "MPL-2.0",
        "EPL-2.0",
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-2.0",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "GPL-3.0",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-2.1",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "LGPL-3.0",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "AGPL-3.0",
    }
)
